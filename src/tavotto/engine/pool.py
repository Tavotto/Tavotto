"""Worker 池（Flask 父进程侧，纯标准库——.venv 里没有 matplotlib）。

每个 (项目, 脚本) 一个常驻子进程；LRU 淘汰，超出 max_alive() 的最久未用者关停。

**池键必须带项目路径**：多个标签页可以各自打开不同的图库，两个项目里
同名的 fig1.py 是两个完全不同的脚本，只按脚本名索引会把 A 项目的会话
交给 B 项目用（画面对不上，还会把 override 写到别人的 Figure 上）。
"""

from __future__ import annotations

import ast
import collections
import contextlib
import contextvars
import copy
import errno
import functools
import hashlib
import json
import logging
import ntpath
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import (
    bridgeboot,
    chartwire,
    config,
    diagexternal,
    envlease,
    execspec,
    executionfact,
    figcapture,
    folderrepair,
    inputbroker,
    inputremap,
    launcher as launcher_mod,
    logsafe,
    longpath,
    outsidereach,
    patchspec,
    pathignore,
    projectenv,
    projectreplica,
    registry,
    replicaputback,
    rootenv,
    runenv,
    runtime,
    scanbudget,
    sysmem,
    texdiag,
    workdir,
    writetripwire,
)

LOG = logging.getLogger("tavotto.engine")

ENGINE_CACHE = config.data_dir() / "cache" / "engine"
WORKER_PY = Path(__file__).resolve().parent / "worker.py"
#: 同时存活的 worker 会话数（每个都端着整套 Figure 的内存）**不再是写死的数**，而是 `max_alive()`
#: 按本机可用内存算出的 [`MIN_ALIVE`, `MAX_ALIVE_CEILING`]（ADR 0159）：写死 3 时，4~6 张图轮流渲染
#: 是 LRU 的最坏情形——每一次都冷启动（实测热渲染约 105ms，冷启动约 1.6s，Windows 上可达 20–40s）。
MIN_ALIVE = 3
MAX_ALIVE_CEILING = 8
#: 新会话的内存预算（matplotlib + numpy + 一整套 Figure）。驻留会话缺少可靠峰值时也用它。
SESSION_MEMORY_ESTIMATE = 500 * 1024 * 1024
#: 只拿可用内存的这一部分给会话池，剩下的留给用户的其它程序和脚本自己的峰值。
MEMORY_SAFETY_FACTOR = 0.5
#: 整数环境变量覆盖（Lab 压测 / 排障）；非整数一律忽略，夹到 [1, `MAX_ALIVE_ENV_LIMIT`]。
MAX_ALIVE_ENV = "TAVOTTO_MAX_ALIVE"
MAX_ALIVE_ENV_LIMIT = 64
#: 内存读数的缓存窗口（秒）：可用内存时刻在变，不必每次取会话都读（macOS 读一次是个子进程）。
MAX_ALIVE_REFRESH = 60.0
#: 自适应上限下降不足这个数时沿用旧值（迟滞，防止边界上反复抖动）。
MAX_ALIVE_HYSTERESIS = 2
#: 测试 / 临时覆盖钩子：给了整数就压过环境变量和自适应（`None` = 自适应）。产品代码不赋值。
MAX_ALIVE: int | None = None


@dataclass(frozen=True)
class _Capacity:
    measured: float
    limit: int
    # 上次测量时池还未满。填满后第一次确实需要新席位时，允许提前重测。
    recheck_on_fill: bool
    # 只在复核已驻留的小图后多留一席，既不传给另一组进程，也不参与普通上限的迟滞。
    residents: tuple[tuple[int, int], ...] = ()

    @property
    def ordinary(self) -> int:
        return self.limit - bool(self.residents)

    def usable(self, now: float, incoming: tuple | None) -> bool:
        if now - self.measured >= MAX_ALIVE_REFRESH:
            return False
        if self.residents and not _same_residents(self.residents):
            return False
        return (
            incoming is None
            or not self.recheck_on_fill
            or len(_workers) < self.limit
            or incoming in _workers
        )


_cap_cache: _Capacity | None = None
_cap_probe = threading.Lock()


def _same_residents(residents: tuple[tuple[int, int], ...]) -> bool:
    current = {id(w): getattr(w, "child_pid", None) for w in list(_workers.values())}
    return all(current.get(identity) == pid for identity, pid in residents)


def _fits_one_more(workers: list, available: int, limit: int) -> tuple[tuple[int, int], ...]:
    """给已有会话按峰值留余量，下一条未知会话仍按完整 500 MiB 预留。

    空闲物理内存已经扣过现有进程的实际工作集。以保守估计值给既有会话计费，
    用同一份估计值重建总预算，仍只分配其中一半。只允许多保留一席。
    """
    if _pending_retirements or len(workers) != len(_workers):
        return ()
    residents = []
    used = 0
    for w in workers:
        pid = getattr(w, "child_pid", None)
        if (
            type(pid) is not int
            or pid <= 0
            or not getattr(w, "built", False)
            or w.build_failed
            or getattr(w, "_evicted", False)
            or _worker_busy(w)
        ):
            return ()
        peak = sysmem.worker_peak_bytes(pid)
        if not peak or not 0 < peak <= SESSION_MEMORY_ESTIMATE // 2:
            return ()
        used += max(SESSION_MEMORY_ESTIMATE // 2, 2 * peak)
        residents.append((id(w), pid))
    # PID 在进程重启时可能变化。整个采样期间必须仍是同一批已建好的会话。
    checked = tuple(residents)
    if (
        len({pid for _, pid in checked}) != len(workers)
        or _pending_retirements
        or len(workers) != len(_workers)
        or not _same_residents(checked)
        or any(not w.built or not w.alive() or _worker_busy(w) for w in workers)
    ):
        return ()
    projected = used + (limit + 1 - len(workers)) * SESSION_MEMORY_ESTIMATE
    return checked if projected <= (available + used) * MEMORY_SAFETY_FACTOR else ()


def cap_from_available(available: int | None, alive: int = 0) -> int:
    """可用内存字节 → 会话上限。读不到（None / 非正数）一律回 `MIN_ALIVE`。

    **池自己的会话占着的那块内存要算回预算**：`available` 是扣掉它们之后的余量，不加回来的话，
    会话越多 → available 越低 → 上限越小 → 淘汰 → 内存回来 → 上限又大 → 冷启动，自激振荡
    （正是要消除的轮转）。预算 = available + alive × 估计值。"""
    if not isinstance(available, int) or available <= 0:
        return MIN_ALIVE
    budget = available + max(0, alive) * SESSION_MEMORY_ESTIMATE
    fit = int(budget * MEMORY_SAFETY_FACTOR // SESSION_MEMORY_ESTIMATE)
    return max(MIN_ALIVE, min(MAX_ALIVE_CEILING, fit))


def _env_cap() -> int | None:
    raw = os.environ.get(MAX_ALIVE_ENV, "").strip()
    try:
        value = int(raw)
    except ValueError:
        return None
    return max(1, min(MAX_ALIVE_ENV_LIMIT, value))


#: workerd 自己的会话上限在 Python 池上限之外多留的余量：写回重放之类的一次性会话也住在 workerd 里，
#: 池满时它们不该把池以为还活着的热会话挤掉。
WORKERD_TRANSIENT_HEADROOM = 2


def workerd_session_cap() -> int:
    """hello 里交给 workerd 的会话上限：**盖住 `max_alive()` 可能取到的最大值**再加一次性会话的余量。

    淘汰策略只归 Python 池（`max_alive()` + LRU，淘汰时关掉 workerd 里那条会话）；workerd 的上限只是
    防失控的兜底，绝不能比池紧——比池紧时 workerd 会按自己的 LRU 悄悄杀掉池以为还活着的会话，
    下一次渲染白白冷启动，导出（`require_built`）直接失败成 `svg_source_unavailable`。
    workerd 进程整个生命期只 hello 一次，而 `max_alive()` 随内存变，所以这里取上界，不取当前值。"""
    return max(MAX_ALIVE_CEILING, _env_cap() or 0) + WORKERD_TRANSIENT_HEADROOM


#: 一次任务要同时握着的会话数（一键排版的几张图）：`{任务键: (张数, 到期)}`。到期自己失效，不靠谁记得撤。
_rooms: dict[str, tuple[int, float]] = {}
_rooms_lock = threading.Lock()
ROOM_TTL = 180.0
#: 任务结束后再留一会儿：紧跟着的「应用」要重画同一批图，当场收回等于马上淘汰又冷启动。
ROOM_GRACE = 30.0


def _session_charge(worker) -> int:
    """一条活会话按多少内存记账：量得到峰值的（Windows）按两倍峰值、至少半个预算；量不到按整个预算。
    与 `_fits_one_more` 同一套口径。"""
    pid = getattr(worker, "child_pid", None)
    peak = None
    if type(pid) is int and pid > 0 and getattr(worker, "built", False):
        peak = sysmem.worker_peak_bytes(pid)
    return max(SESSION_MEMORY_ESTIMATE // 2, 2 * peak) if peak else SESSION_MEMORY_ESTIMATE


def _room_fits(count: int) -> bool:
    """现在的内存装不装得下同时 `count` 条会话：已在的按 `_session_charge`、没起的按整个预算，
    合计仍只用 `MEMORY_SAFETY_FACTOR` 那一份（与 `cap_from_available` 同一条线，只是已在的按实测记账）。"""
    workers = [w for w in list(_workers.values()) if w.alive()]
    used = sum(_session_charge(w) for w in workers)
    available = sysmem.available_memory_bytes()
    if not isinstance(available, int) or available <= 0:
        return False
    projected = used + max(0, count - len(workers)) * SESSION_MEMORY_ESTIMATE
    return projected <= (available + used) * MEMORY_SAFETY_FACTOR


def reserve_sessions(owner: str, count: int) -> bool:
    """`owner` 这次任务接下来要同时用 `count` 条会话。回「这么多条同时活着放不放得下」（False = 调用方一张张来）。

    各任务的张数**求和**记账：合计超过天花板或内存装不下就回 False、什么都不留（淘汰行为与没调过一样）；
    放得下就在任务期间把 `max_alive()` 至少抬到合计张数。钩子 / 环境变量给了上限时只看它。
    一条会话谈不上并行。每个请求调一次：续期，内存变紧了也就当场收回。"""
    if count <= 1:
        return True
    explicit = max_alive(explicit_only=True)
    if explicit is not None:
        return count <= explicit
    with _rooms_lock:
        total = count + sum(n for other, n in _live_rooms().items() if other != owner)
        try:
            fits = total <= MAX_ALIVE_CEILING and _room_fits(total)
        except Exception:  # noqa: BLE001 - 估不出来就当放不下
            fits = False
        if fits:
            _rooms[owner] = (count, time.monotonic() + ROOM_TTL)
        else:
            _rooms.pop(owner, None)
    return fits


def release_sessions(owner: str, *, now: bool = False) -> None:
    """任务结束：留 `ROOM_GRACE` 秒后失效；`now`（项目关了）当场撤。"""
    with _rooms_lock:
        held = _rooms.get(owner)
        if held and now:
            _rooms.pop(owner, None)
        elif held:
            _rooms[owner] = (held[0], min(held[1], time.monotonic() + ROOM_GRACE))


def _live_rooms() -> dict[str, int]:
    """还没到期的预约 `{任务键: 张数}`，顺手丢掉到期的。"""
    at = time.monotonic()
    live = {}
    for owner, (count, until) in list(_rooms.items()):
        if until <= at:
            _rooms.pop(owner, None)
        else:
            live[owner] = count
    return live


def _room() -> int:
    return min(sum(_live_rooms().values()), MAX_ALIVE_CEILING)


def max_alive(*, incoming: tuple | None = None, explicit_only: bool = False) -> int | None:
    """worker 会话数上限的**唯一出处**（淘汰、冷启动容量、发布账本都问它）。

    优先级：`MAX_ALIVE` 钩子 > 环境变量 `TAVOTTO_MAX_ALIVE` > 按可用内存自适应（缓存 `MAX_ALIVE_REFRESH` 秒）。
    `explicit_only`：只问钩子 / 环境变量给没给（没给回 None，不读内存）。
    **不要在持 `_lock` 时调**：macOS 上读内存是一个带超时的子进程。"""
    global _cap_cache
    if MAX_ALIVE is not None:
        return int(MAX_ALIVE)
    env = _env_cap()
    if env is not None:
        return env
    if explicit_only:
        return None
    return max(_measured_cap(incoming), _room())


def _measured_cap(incoming: tuple | None) -> int:
    global _cap_cache
    cached = _cap_cache
    if cached and cached.usable(time.monotonic(), incoming):
        return cached.limit
    # 新项目第一次测量时常常还是空池。小图实际占用若远小于估计，不能拿空池的
    # 读数淘汰热会话一分钟。只在前台新键将挤出会话时复核，仍用同一条预算公式。
    # 并发冷请求共用一次读数，持探测锁时不取池锁；热请求可直接用有效缓存。
    with _cap_probe:
        cached = _cap_cache
        now = time.monotonic()
        if cached and cached.usable(now, incoming):
            return cached.limit
        # 锁外近似读。未清掉的死会话不能充当可用内存。
        try:
            workers = [w for w in list(_workers.values()) if w.alive()]
        except Exception:  # noqa: BLE001 - 近似值，读不到按 0
            workers = []
        alive = len(workers)
        if (
            cached
            and not cached.residents
            and now - cached.measured < MAX_ALIVE_REFRESH
            and alive < cached.limit
        ):
            return cached.limit
        available = sysmem.available_memory_bytes()
        cap = cap_from_available(available, alive)
        measured = isinstance(available, int) and available > 0
        if measured and cached and cached.ordinary - MAX_ALIVE_HYSTERESIS < cap < cached.ordinary:
            cap = cached.ordinary
        residents = ()
        new_seat = alive == cap and incoming is not None and incoming not in _workers
        renew = (
            alive == cap + 1
            and cached is not None
            and cached.residents
            and _same_residents(cached.residents)
        )
        if measured and cap < MAX_ALIVE_CEILING and (new_seat or renew):
            residents = _fits_one_more(workers, available, cap)
        recheck = measured and alive < cap < MAX_ALIVE_CEILING
        if residents:
            cap += 1
        _cap_cache = _Capacity(now, cap, recheck, residents)
        return cap


#: 取会话的**意图**（闭集；缺省 foreground = 老请求、老前端）。`neighbour` = 前端「顺手补渲染」视口里别的图
#: （跨图对齐，ADR 0128）：不刷新 LRU 时间、需要冷启动而池已满时不挤掉别人（`BACKGROUND_DEFERRED`）。
PURPOSE_FOREGROUND = "foreground"
PURPOSE_NEIGHBOUR = "neighbour"
PURPOSES = (PURPOSE_FOREGROUND, PURPOSE_NEIGHBOUR)
#: 内部意图（不在 `PURPOSES` 里：`/api/engine/render` 的 `purpose` 字段不接受它）：打开项目后的后台预热（ADR 0160）。
#: 与 neighbour 同样不刷新 LRU、池满不挤别人；另外**绝不跑环境决定**（见 `PrewarmDeferred`）。
PURPOSE_PREWARM = "prewarm"
_INTERNAL_PURPOSES = (PURPOSE_PREWARM,)
#: 预热需要真去决定 / 探测环境时抛它：`acquire()` 在跑 `ENVIRONMENT_DECIDERS` 之前就停下，一个子进程都没起、
#: 一条记录都没写；预热吞掉它，第一次真渲染走原路径。
PREWARM_NEEDS_DECISION = "prewarm_environment_needs_decision"
#: 后台补渲染这次没做（冷启动会淘汰别的会话）。**不是失败**：调用方保留旧画面、不报错。
BACKGROUND_DEFERRED = "background_render_deferred"
_purpose: contextvars.ContextVar[str] = contextvars.ContextVar(
    "tavotto_acquire_purpose", default=PURPOSE_FOREGROUND
)


def _note_dispatch(worker) -> None:
    """请求真正发给 worker 的那一刻刷新 LRU 时间——**后台（neighbour）意图不刷新**。

    只在 `acquire()` 里跳过不够：随后的 `override` 经 `_request_observed` / `_call_observed` 发出时
    会无条件写 `last_used`，后台补渲染照样把前台会话刷成最新。两条控制面都走这一个函数，读的是同一个 ContextVar。"""
    if current_purpose() == PURPOSE_FOREGROUND:
        worker.last_used = time.time()


@contextlib.contextmanager
def acquire_purpose(purpose: str):
    """在这个上下文里的 `acquire()` 按 `purpose` 取会话（线程 / 请求局部）。未知取值抛 ValueError。"""
    if purpose not in PURPOSES and purpose not in _INTERNAL_PURPOSES:
        raise ValueError(f"unknown acquire purpose: {purpose!r}")
    token = _purpose.set(purpose)
    try:
        yield
    finally:
        _purpose.reset(token)


def current_purpose() -> str:
    return _purpose.get()


#: 取到会话（`acquire`）到它第一次真正拿到 `w.lock` 发请求之间的**租约**（秒）。
#: 租约期内的会话不被 LRU 淘汰：调用方已经拿着它的引用，淘汰线程的 `shutdown()` 与
#: 调用方的请求在 `w.lock` 上竞争，淘汰一赢，调用方读到的就是「自己以退出码 0 结束了」
#: ——其实是池自己刚把它优雅关掉（4 张图同时渲染、`MAX_ALIVE=3` 时稳定出现一张）。
#: 有界：取了会话却始终不发请求的调用方（只读属性、中途出错）不能让会话永远淘汰不掉。
ACQUIRE_LEASE = 30.0


#: 会话**正被某个调用方使用**的计数（`hold()`）：>0 的会话不被 LRU 淘汰，与租约同一道门（`_is_leased`）。
#: 租约只盖「取到会话 → 第一条请求拿到锁」；第一条请求一开始租约就清零，之后一次渲染里的
#: build → override 两条请求之间、以及 build 跑了好几秒的这段，会话都是「最久未用」的 LRU 候选——
#: 4 张图同时冷启动、上限为 3 时，淘汰线程收掉的恰是正在 build 的那条，调用方被迫重取会话，重取又淘汰别的，
#: 一圈下来重试用完，用户看到「会话刚被收掉」（上限因此是软的：忙的会话不算，忙完下一次取会话再收）。
_holds_lock = threading.Lock()


@contextlib.contextmanager
def hold(worker):
    """调用方在这个上下文里使用 `worker`：期间它不会被 LRU 淘汰。对没有这个属性槽的替身静默无效。"""
    try:
        with _holds_lock:
            worker._holds = getattr(worker, "_holds", 0) + 1
    except AttributeError:
        yield
        return
    try:
        yield
    finally:
        with _holds_lock:
            worker._holds = max(0, getattr(worker, "_holds", 1) - 1)


# ---- 引擎缓存治理（对照 app.prune_render_cache / prune_backups） ------------
#: cache/engine/ 全部会话目录的总预算。比渲染缓存的 500MB 宽：这里躺着
#: 600dpi 的导出件与预览 SVG，一个会话就顶得上一堆缩略图。
ENGINE_CACHE_MAX_BYTES = 1024 * 1024 * 1024
#: 会话目录数上限。光有容量上限治不了「删掉的项目 / 改过名的脚本」留下的空壳：
#: 每个都小得可怜，加起来永远撞不到容量线，却会一直堆到几百个。
ENGINE_CACHE_KEEP = 40
#: 「最后使用时间」落盘的节流窗口（秒）——每次 override 都 utime 一遍纯属浪费。
_TOUCH_INTERVAL = 60.0
#: 两次清理之间的最小间隔（秒）：清理要遍历整棵缓存树，不能挂在每次渲染上。
_PRUNE_INTERVAL = 3600.0
_last_prune = 0.0

#: `shutdown_all(wait=True)` 等一个 worker 优雅关停的上限（秒）。
#: 提成常量是为了让测试能改短——真等 10 秒的用例没人愿意跑。
_SHUTDOWN_JOIN_TIMEOUT = 10.0

#: `kill()` 之后等进程**真正消失**（被 wait/reap）的上限（秒）。
#: `Popen.kill()` 在两个平台上都只是「发出」请求：POSIX 是 SIGKILL，Windows 是
#: TerminateProcess，调用返回都不代表进程没了，更不代表它打开的文件句柄已经
#: 还给系统。Windows 上句柄还在，那棵 `_replay-…` 目录就删不掉。
_REAP_TIMEOUT = 5.0

#: 一次性目录删除的有限退让（秒，累计 0.35s 封顶）。进程已经 reap 过了，还删
#: 不掉只可能是杀毒软件 / 索引器 / 资源管理器这类第三方扫描的瞬时占用——
#: 毫秒级就过去。**不许无限重试**，更不许拿它替代 `proc.wait()`。
_RMTREE_BACKOFF = (0.0, 0.05, 0.1, 0.2)

# ---- 单次请求的超时上限（秒） ----------------------------------------------
#: 无超时的 `readline()` 是会话级死锁的源头：脚本写了死循环（或某个 C 扩展
#: 卡住），发出请求的线程就持着 `w.lock` 永远等下去，这个会话从此谁也用不了，
#: 连 `shutdown()` 都抢不到锁。宁可杀掉重来——超时或状态未知的 worker 一律
#: 不复用（kill 之后下一次 `get()` 自动重建）。
#: 各档按「正常情况下最坏要多久」给：build 要跑用户整个脚本（heavy 分钟级），
#: 导出是 600dpi 全质量出图，override / 预览是热态操作。
#: 冷启动 build 的**平坦**预算。safe 档已经改用静默看门狗（见下），这个常量留给
#: 没有看门狗的那些消费者（native 会话与 barrier，`nativesession` / `bridge`）。
BUILD_TIMEOUT = 900.0

#: **「它是卡死了还是在慢慢算」——这个问题不该由用户先回答一遍**（ADR 0050）。
#:
#: worker 的 stderr 直接落进 `worker.log`，而用户脚本的 stdout 也被 worker
#: 重定向到 stderr——所以**日志文件长大了就是脚本还在往前跑**。卡死的脚本
#: 不会再有任何输出；慢脚本（那九个 ovito 分析每 50 帧打一行）会一直打。
#: 两者用这一条就分得开，不需要注册表里先有人把它归类。
#:
#: 判据换成「**多久没有任何动静**」之后：会打进度的脚本**在引擎侧**不再有总时长
#: 上限（只剩下面 `BUILD_HARD_TIMEOUT` 兜底），完全静默的脚本仍有
#: `BUILD_IDLE_TIMEOUT` 这一档（比换掉的那个平坦 900 秒宽）。
#: **画布前端按同一个信号续期**（#1207）：看门狗每次 stat 看到日志长大，就经
#: `ProgressListeners` 发一条 `render.progress`（节流 `PROGRESS_EMIT_INTERVAL`），
#: `web/src/store/renderStore.ts` 的看门狗收到就把租约续上，总上限对齐
#: `BUILD_HARD_TIMEOUT`——会打进度的冷启动脚本在画布上也等得到出图。
#: 没有进度通道的消费者（MCP 内嵌画布：iframe 里没有事件流）退回按 cost 分档
#: 的静默窗口（2 / 5 / 15 分钟），与改动前一致。
BUILD_IDLE_TIMEOUT = 1200.0
#: 兜底：`while True: print(i)` 这种一直有输出的死循环，看门狗永远等不到静默。
#: 它罕见，但不能没有头——真撞上时用户看到的仍是一条说得清的超时。
BUILD_HARD_TIMEOUT = 4 * 3600.0
#: 看门狗多久看一眼日志。一次 `stat`，几十微秒；给得再密也没有意义。
_PROGRESS_POLL = 2.0
#: 「日志仍在增长」对外发进度事件的最小间隔（秒）。前端租约窗口（最短 2 分钟）
#: 是它的二十几倍，丢几个事件不会误判；发得再密只是在刷 SSE 队列。
PROGRESS_EMIT_INTERVAL = 5.0


class ProgressListeners:
    """某个 worker 的 build 进度订阅者（#1207）。

    **谁等这次 build，谁就订阅**——不止触发它的那个请求：同一把 `w.lock` 后面排队的
    重试 / 另一个变体 / 另一个面板都登记自己的回调，build 线程每次看到日志长大就
    扇出给所有人，所以重试也能收到续期而不是再超时一次。订阅者增减与扇出各自持一把
    只护 `_items` 的小锁，**不碰 `w.lock`**（不改池的锁结构）。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: list[Callable[[], None]] = []
        self._last_emit = 0.0

    @contextlib.contextmanager
    def listen(self, callback: Callable[[], None]):
        with self._lock:
            self._items.append(callback)
        try:
            yield
        finally:
            with self._lock:
                with contextlib.suppress(ValueError):
                    self._items.remove(callback)

    def note_growth(self, now: float | None = None) -> bool:
        """日志刚长大：距上次发出已满 `PROGRESS_EMIT_INTERVAL` 才扇出。回是否发了。"""
        now = time.monotonic() if now is None else now
        with self._lock:
            if not self._items or now - self._last_emit < PROGRESS_EMIT_INTERVAL:
                return False
            self._last_emit = now
            items = list(self._items)
        for cb in items:
            try:
                cb()
            except Exception:  # noqa: BLE001 —— 进度是旁路，订阅者出错不许影响 build 的看门狗
                LOG.debug("build 进度回调失败", exc_info=True)
        return True


#: **build 超时有自己的稳定码**：它的下一步（读脚本自己的输出）与热态操作超时
#: 完全不同。`override` / `export` / 预览走 `REQUEST_TIMEOUT` / `EXPORT_TIMEOUT`。
BUILD_TIMEOUT_CODE = "worker_build_timeout"
REQUEST_TIMEOUT = 300.0  # override / render_png / preview_png
EXPORT_TIMEOUT = 600.0
#: 优雅关停：worker 收到就 SystemExit，等不到 5 秒说明它根本没在读 stdin。
SHUTDOWN_TIMEOUT = 5.0
#: 进程级失败（session_dead 等 `_FATAL_CODES`）时从 worker.log 取几行给用户看。
#: 默认的 30 行装不下 faulthandler 的一段栈：matplotlib 的 draw 栈随便就四五十帧，
#: 崩在最上面那一帧（用户最需要的那一行）会被顶出去，尾巴里只剩引擎自己的帧。
FATAL_TAIL_LINES = 120

#: 协议管道 EOF 之后等子进程**自己**退出的宽限（秒）——与 workerd 的
#: `EXIT_GRACE` 同一个数。EOF 那一刻直接 kill 的话，退出码永远是 TerminateProcess /
#: SIGKILL 那一个，真正的死因（access violation / DLL 加载失败 / sys.exit）就被盖掉了。
EXIT_GRACE = 1.5

#: 退出码 → 一句人话。**两条控制面共用的唯一解释表**：workerd 只如实报数
#: （`ExitReport`），Python 池报 `Popen.returncode`，怎么解释都在这里。
#: Windows 的 NTSTATUS 由 `Popen.returncode` / Rust `ExitStatus::code()` 按有符号
#: 32 位交出来（0xC0000005 → -1073741819）——表里两种写法都列，免得读的人再换算。
_EXIT_EXPLANATIONS: dict[int, str] = {
    0: (
        "自己以退出码 0 结束了。渲染进程不该主动退出：多半是脚本或它 import 的库"
        "调用了 sys.exit() / os._exit()，或者把 stdout 关掉了"
    ),
    1: "退出码 1：Python 层的致命错误，或进程被外部终止；原因看下面的输出",
    -1073741819: (  # 0xC0000005
        "access violation（0xC0000005）：某个 C 扩展或 DLL 越界。"
        "常见于 Conda 与 pip 混装之后 numpy / Pillow / freetype 的 DLL 版本对不上"
    ),
    -1073740791: "0xC0000409：栈缓冲区越界或 abort()（C 扩展的断言失败常报这个）",
    -1073741515: "0xC0000135：找不到某个 DLL（环境没激活时 Conda 的 Library\\bin 不在搜索路径上）",
    -1073741502: "0xC0000142：某个 DLL 初始化失败",
    -1073740940: "0xC0000374：堆损坏（C 扩展写坏了内存）",
    -1073741571: "0xC00000FD：栈溢出（递归过深，或某个 C 扩展用光了栈）",
    -1073741510: "0xC000013A：收到 Ctrl+C / 控制台被关闭",
}
#: **只在 Windows 上成立**的退出码：POSIX 的 abort() 走信号 6（下表），退出码 3 在那里
#: 只是某个 `os._exit(3)`——把它说成「C 扩展中止」会把排障引到错的方向（评审 #443 第八轮）。
#: NTSTATUS 那几条是负数，POSIX 的退出码 0–255 撞不上，不用分表。
_NT_EXIT_EXPLANATIONS: dict[int, str] = {
    3: (
        "abort()：C 库或扩展主动中止（典型：两份 libiomp5md.dll 的 OMP Error #15、断言失败；"
        "Windows 上经 C 运行时信号路径转发的段错误也走到这里）"
    ),
}
#: `surrogateescape` 给每个解不出的字节留下的痕迹：U+DC80–U+DCFF。合法 UTF-8 解出来的
#: 文本里不可能有孤立代理项，所以「行里有这一段」⇔「管道上有坏字节」，不会误伤正文里
#: 真的 U+FFFD。Popen 用它而不是 `errors="replace"`：`replace` 把坏字节洗成 U+FFFD，
#: 夹在合法 JSON 字串里的话整条响应照样解析成功、被当成正常结果收下——`_parse_line`
#: 在解析 JSON 之前拦（评审 #443 第九轮；workerd 读线程同一口径）。
_BAD_BYTES = re.compile("[\udc80-\udcff]")
_SIGNAL_EXPLANATIONS: dict[int, str] = {
    6: "SIGABRT：C 库或扩展主动中止（断言失败、两份 OpenMP 运行时）",
    9: "SIGKILL：被系统或别的进程杀掉（内存不足时 OOM killer 最常见）",
    11: "SIGSEGV：某个 C 扩展或动态库越界",
    15: "SIGTERM：被别的进程终止",
}


def describe_exit(report: dict | None, *, windows: bool | None = None) -> str:
    """`{"code", "signal", "lingered"}` → 用户能据以行动的一句话。

    不认识的退出码如实报数字，不猜；`None` = 没拿到退出状态（老 workerd、
    假 Popen）。faulthandler 写进 worker.log 的栈是它的下半句——调用方把日志
    尾巴一起交出去。`windows` 默认按本机判，只给用例覆盖另一个平台的那一列。
    """
    if windows is None:
        windows = os.name == "nt"
    if not isinstance(report, dict):
        return "退出状态未知"
    if report.get("lingered"):
        return "关掉了协议管道但没有退出，已被终止（脚本或它调用的库关掉了 stdout？）"
    code = report.get("code")
    signal = report.get("signal")
    if isinstance(code, int) and not isinstance(code, bool):
        # Windows 的 NTSTATUS：Python 的 `Popen.returncode` 交的是无符号 DWORD
        # （3221225477），Rust 的 `ExitStatus::code()` 交的是它按 i32 的样子
        # （-1073741819）。同一个死因两个数——统一成有符号的那一个再查表。
        if code >= 2**31:
            code -= 2**32
        explained = _EXIT_EXPLANATIONS.get(code) or (windows and _NT_EXIT_EXPLANATIONS.get(code))
        return explained or f"退出码 {code}"
    if isinstance(signal, int) and not isinstance(signal, bool):
        return _SIGNAL_EXPLANATIONS.get(signal) or f"被信号 {signal} 终止"
    return "退出状态未知"


def exited_on_its_own(report: dict | None) -> bool:
    """这份退出状态说的是「它自己死的」，还是「被人杀的 / 没拿到」？

    给 probe 这类要分「用户取消 / 会话被回收」与「脚本把进程带崩了」的调用方。
    判「被杀」只认我们自己会用的手段：POSIX 的 SIGKILL / SIGTERM，Windows 的
    TerminateProcess（退出码 1——它与 Python 层致命错误的退出码撞车，这里宁可把
    一次真崩溃说成「被终止」，也不把一次取消说成「脚本坏了」）。`lingered` 的
    进程是我们收掉的，同样不算。没拿到状态一律 False。
    """
    if not isinstance(report, dict) or report.get("lingered"):
        return False
    code, signal = report.get("code"), report.get("signal")
    if isinstance(signal, int) and not isinstance(signal, bool):
        return signal not in (9, 15)
    if isinstance(code, int) and not isinstance(code, bool):
        return not (os.name == "nt" and code == 1)
    return False


def exit_report(proc, grace: float = EXIT_GRACE) -> dict | None:
    """Python 池的 `ExitReport`（与 workerd 的同形）：EOF 之后先给 `grace` 秒等它
    自己退出，没退就 kill。回 `None` 表示这不是一个能问退出状态的进程对象。"""
    wait = getattr(proc, "wait", None)
    if not callable(wait):
        # 问不出退出状态的进程对象（协议用例的假 Popen）：至少把它杀掉——
        # 这条路径以前就是「EOF 即 kill」，不能因为多问了一句就把 kill 丢了。
        try:
            proc.kill()
        except OSError:
            pass
        return None
    lingered = False
    try:
        try:
            code = wait(timeout=grace)
        except subprocess.TimeoutExpired:
            lingered = True
            try:
                proc.kill()
            except OSError:
                pass
            code = wait(timeout=grace)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"code": None, "signal": None, "lingered": lingered}
    if not isinstance(code, int) or isinstance(code, bool):
        return None
    # POSIX 的 Popen 用负数表示信号；Windows 上负数是 NTSTATUS，不许混成信号
    if os.name != "nt" and code < 0:
        return {"code": None, "signal": -code, "lingered": lingered}
    return {"code": code, "signal": None, "lingered": lingered}


def session_dead_message(report: dict | None, log_tail: str, log_path) -> str:
    """`session_dead` 的用户可读形态——两条控制面同一句话。

    三段：它怎么死的（退出码的解释）；有没有留下话（worker.log 这一代的尾巴
    空不空——空的话要**说出来**，否则用户面对一个空的「展开输出」以为界面坏了）；
    日志在哪（**两种情况都给**：响应里只带尾巴，要看全文得知道路径）。
    """
    text = f"渲染进程退出了：{describe_exit(report)}。会话已作废，下一次操作会重建。"
    if (log_tail or "").strip():
        text += f" 它最后的输出在下面（完整日志：{log_path}）。"
    else:
        text += (
            f" 它退出前没有留下任何输出（worker.log 这一代是空的：{log_path}）"
            "——这通常是进程级崩溃，不是脚本抛的异常。"
        )
    return text


# ---- worker 协议 v1（契约见 docs/adr/0003-worker-protocol-v1.md） -----------
#: 请求信封的协议版本。worker 双栈兼容（无此字段 = legacy），父进程只发 v1。
PROTOCOL_VERSION = 1

#: 池方法名 → v1 线上命令名。`override` 这个叫法留在 Python API 上（app.py
#: 一路这么叫），线上统一叫 `render`——v1 的命令表是给 Rust supervisor 看的，
#: 那里没有历史包袱，不该背我们的旧名字。
_V1_CMD = {"override": "render"}


def build_envelope(obj: dict, *, generation: int = 0, revision: int = 0) -> dict:
    """把 `{"cmd": …, 其余参数}` 装进 v1 信封——**调用侧的唯一出处**。

    `stem` 走顶层（它是「这条请求作用在哪张图上」，与命令参数不是一回事），
    其余参数进 `payload`。带 patches 的命令顺手算上 canonical hash——执行侧
    会自己再算一遍对一下，两边序列化分歧当场暴露（这条自检为的是将来 Rust
    supervisor 接手时不会静默地发出「看起来一样其实不一样」的 patch 列表）。

    `EngineWorker`（stdin/stdout）与 native bridge（loopback socket）都吃这
    一份：**换传输不换协议**（ADR 0020 §6）。在 bridge 里另拼一遍信封，
    就是造第二套协议语义——它一开始逐字相同，然后在某次「只给 bridge 加个
    字段」之后分叉。
    """
    payload = dict(obj)
    cmd = payload.pop("cmd")
    stem = payload.pop("stem", None)
    env = {
        "protocol_version": PROTOCOL_VERSION,
        "request_id": f"r-{uuid.uuid4().hex}",
        "worker_generation": generation,
        "render_revision": revision,
        "cmd": _V1_CMD.get(cmd, cmd),
        "payload": payload,
    }
    if stem is not None:
        env["stem"] = stem
    if "patches" in payload:
        env["canonical_patch_hash"] = patchspec.patch_hash(payload["patches"])
    return env


#: (项目, 脚本) → 已经起过第几代 worker。supervisor 靠 generation 分辨
#: 「这条响应属于哪一代」：会话被超时 kill 后重建，晚到的旧响应必须能被认出来
#: 丢弃，否则新会话会被上一代的 manifest 污染。
_generations: dict[tuple[str, ...], int] = {}
#: 单独一把锁：`EngineWorker.__init__` 是在 `get()` 持着 `_lock` 时调用的，
#: 在里面再抢 `_lock` 会直接自锁死（threading.Lock 不可重入）。
_gen_lock = threading.Lock()

#: 渲染解释器的环境变量覆盖。**读取端只有 `worker_python_env()` 一处**——
#: 旧名 `MM_WORKER_PYTHON` 是 Magic Matplot 时代传下来的，改名到 Tavotto 时
#: 一并换成新名，但它写在用户自己的 shell rc / CI 配置 / conda 环境里，
#: 我们改不到，所以读取端两个都认（新名优先）。
WORKER_PYTHON_ENV = "TAVOTTO_WORKER_PYTHON"
LEGACY_WORKER_PYTHON_ENV = "MM_WORKER_PYTHON"


def worker_python_env() -> str | None:
    """环境变量指定的渲染解释器（新名优先，回退旧名）；都没设返回 None。

    空字符串按「没设」处理：`TAVOTTO_WORKER_PYTHON=` 在 CI 里是「清掉它」的
    惯用写法，当成一个路径去探测只会白等一轮超时。
    """
    pair = worker_python_env_pair()
    return pair[1] if pair else None


def worker_python_env_pair() -> tuple[str, str] | None:
    """(变量名, 值)——**哪个**变量给的值。

    界面上「清掉环境变量后重启」那句要点名：旧名 `MM_WORKER_PYTHON` 供的值与
    新名同样算 `env_override`，只让用户清 `TAVOTTO_WORKER_PYTHON` 的话，固定
    还在、卡片重启后照旧挡着（Codex 评审 #469 P1）。
    """
    import os

    for name in (WORKER_PYTHON_ENV, LEGACY_WORKER_PYTHON_ENV):
        val = os.environ.get(name)
        if val:
            return name, val
    return None


#: 解释器来源（环境状态 API 与诊断包都用这套字符串，别在别处另起名字）
SOURCE_ENV = "env_override"  # TAVOTTO_WORKER_PYTHON
SOURCE_CONFIGURED = "configured"  # 用户在设置里指定的
SOURCE_MANAGED = "managed_venv"  # Tavotto 在源码模式下自建的 venv
SOURCE_BUNDLED = "bundled"  # Windows 桌面版随包附带的私有 runtime
SOURCE_CURRENT = "current_process"  # Flask 自己这个解释器（pip install tavotto[worker]）
SOURCE_SYSTEM = "system"  # 探测到的系统 Python / Conda
SOURCE_PROJECT_VENV = "project_venv"  # 项目自带的 .venv（内置缺依赖时自动接手）
#: Tavotto 替**这个项目**建的隔离环境（ADR 0019 的受控依赖修复）。与
#: `SOURCE_MANAGED` 刻意分开：那个是全局的 `worker-env/`（「这台机器上没有
#: 科学栈」的兜底），这个是项目作用域的，两者的排障含义完全不同。
SOURCE_MANAGED_PROJECT = "managed_project_env"

#: 给人看的来源名（诊断包与日志用；前端有自己的一份文案）
SOURCE_LABELS = {
    SOURCE_ENV: "环境变量 TAVOTTO_WORKER_PYTHON",
    SOURCE_CONFIGURED: "你在设置里指定的环境",
    SOURCE_MANAGED: "Tavotto 自建的环境",
    SOURCE_BUNDLED: "Tavotto 内置环境",
    SOURCE_CURRENT: "Tavotto 自身的解释器",
    SOURCE_SYSTEM: "系统 Python / Conda",
    SOURCE_PROJECT_VENV: "项目自带的虚拟环境",
    SOURCE_MANAGED_PROJECT: "Tavotto 为这个项目建的环境",
}

# 解释器选择、同请求合并与重置共用一把短锁。构造 worker 时调用者可能已经持有 _lock。
# 锁内只交换内存快照，不探测、不等另一个请求、不读盘。
_python_state_lock = threading.Lock()
_python_epoch = 0


@dataclass(frozen=True)
class _ProbeTarget:
    python: str
    context: str
    fingerprint: tuple
    epoch: int

    @classmethod
    def read(cls, python: str) -> "_ProbeTarget":
        with _python_state_lock:
            epoch = _python_epoch
        return cls(
            python,
            launcher_mod.context_key(python),
            projectenv.interpreter_fingerprint(python),
            epoch,
        )


_worker_choice: tuple[_ProbeTarget, str] | None = None
_workers: dict[tuple[str, ...], "EngineWorker"] = {}
# Detached workerd handles whose supervisor close has not been confirmed. A
# parent object's _dead flag does not prove its spawn-hash entry was removed.
_pending_retirements: dict[tuple[str, ...], list["WorkerdWorker"]] = {}


class _PendingSpawn:
    """单个池键在池锁外执行 `_new_worker()` 时的 single-flight 占位。

    由模块级 `_lock` 保护登记、摘除与作废位：
    - 不同键的 `acquire()` 互不阻塞（冷启动与热命中并发执行）；
    - 同键并发 `acquire()` 合并到同一次 `_new_worker()`，异常同样只触发一次并广播给同键等待者；
    - 创建期间若收到作废 / 关停 / 强制取消 / 装包租约，占位会立即从 `_inflight` 移入
      `_obsolete_inflight` 并置 `invalidated`，产出的旧会话在锁外立即关闭，绝不泄漏进 `_workers`。
    """

    def __init__(
        self,
        key: tuple[str, ...],
        entry: str,
        python: str,
        background: bool,
        base: str = "",
    ) -> None:
        self.key = key
        self.entry = entry
        self.python = python
        self.background = background
        self.base = base
        self.event = threading.Event()
        self.worker: object | None = None
        self.error: BaseException | None = None
        self.invalidated: bool = False
        self.invalidate_force: bool = False
        #: 普通 `invalidate(..., force=False)` / `invalidate_project()` 作废时允许同键发起方与等待者
        #: 按上限重新循环另起新会话；`invalidate(..., force=True)` / `shutdown_all()` / `force_cancel()` /
        #: 装包停会话则置 False，不复活会话。
        self.waiter_retry: bool = False
        #: 关停已作废在飞会话的结果是否被确认（供 `force_cancel()` / `invalidate(force=True)` 核对）。
        self.close_confirmed: bool = True


#: 正在池锁外创建的活跃池键 → single-flight 占位（仅在 `_lock` 内读写）。
_inflight: dict[tuple[str, ...], _PendingSpawn] = {}
#: 启动途中被作废、尚未收尾完成的占位（按池键归组，仅在 `_lock` 内读写）：
#: 已从 `_inflight` 摘除，但仍计入容量上限、缓存目录豁免，并防止同键新启动在旧会话关闭前重入。
_obsolete_inflight: dict[tuple[str, ...], list[_PendingSpawn]] = {}
#: 名额被正在收尾的会话占着时，最多容忍多久**一条都没收完**（秒；每收完一条重新计）；到点才如实报「未确认关闭」。
#: 大于 workerd 一次关闭的上限（`SHUTDOWN_TIMEOUT` + 5 s 余量）
RETIRE_WAIT = 15.0
#: 有会话收尾完（确认或失败）时叫醒在等名额的 `_acquire`。自带一把独立的锁，等待者不持 `_lock`
_retire_done = threading.Condition()
#: 有在飞创建收尾完时叫醒按 `max_alive()` 限流等待的前台 `_acquire`。独立锁，等待者不持 `_lock`
_spawn_slot_cond = threading.Condition()
_spawn_slot_seq = 0


def _notify_spawn_slot() -> None:
    """（不持 `_lock`）递增并发创建名额序号并唤醒等待者。"""
    global _spawn_slot_seq
    with _spawn_slot_cond:
        _spawn_slot_seq += 1
        _spawn_slot_cond.notify_all()


def _wait_for_spawn_slot(seen_seq: int) -> None:
    """（不持 `_lock`）等到至少有一条在飞创建完成或状态推进。"""
    with _spawn_slot_cond:
        _spawn_slot_cond.wait_for(lambda: _spawn_slot_seq != seen_seq)


def _run_payload(run) -> dict:
    """Exact argv only crosses the private request pipe, never spawn argv/env/logs.

    Include it on executable requests too: a workerd retry can transparently reopen
    a child before render/export, which must rebuild with this frozen selection.
    """
    if run is None:
        return {}
    private = {"input_key": run.input_key} if run.sensitive else {}
    return {
        "run": {
            "config_id": run.config_id,
            "argv": list(run.argv),
            "sensitive": run.sensitive,
            **private,
        }
    }


def _worker_key(
    figures_dir, script_name, artifact_source=None, run=None, write_roots=None, *, task=None
):
    """池键 = (项目, 脚本[, selected-artifact 字节身份][, 运行配置][, 写入根绊线])。

    **绊线段（#898）**：MCP 来源的 safe 运行在 worker 里装写入根绊线，它是 worker 的身份——同一脚本，
    MCP 与 GUI 取到的永远是两条会话（`execspec.write_roots_key`，没装绊线时没有这一段，键逐字节不变）。

    **运行环境段（ADR 0221 修订 §九-2）**：项目设了 `run_environment`（环境变量 / PATH 前置 / DLL 目录）时多一段 `runenv.key`——
    变了就是另一条会话；没设就没有这一段，键逐字节不变。

    **运行配置段（T03）**：同一脚本不同 argv 是不同的执行，永不共用一条热会话（否则 A 配置的图会被当成
    B 配置的结果）。段内容是 `RunSelection.key`（带进程随机密钥的摘要），不是 argv 原文或裸 hash。
    `invalidate()` 等按 `k[:2]` 取前缀，所以"这个脚本变了"会把它的全部配置变体一起作废。"""
    if task is not None:
        if (
            task != "chart"
            or script_name
            or artifact_source is not None
            or run is not None
            or write_roots is not None
        ):
            raise ValueError("Invalid fixed worker task identity")
        return (_norm_dir(figures_dir), "", "task:chart")
    key = (_norm_dir(figures_dir), script_name)
    identity = figcapture.selected_artifact_key(artifact_source)
    key = (*key, identity) if identity else key
    key = (*key, f"run:{run.key}") if run is not None else key
    key = (*key, run_env) if (run_env := runenv.key(figures_dir)) else key
    return (*key, execspec.write_roots_key(write_roots)) if write_roots is not None else key


def execution_identity(
    figures_dir, script_name, entry: str, artifact_source=None, run=None
) -> tuple:
    """此刻起一条这个脚本的会话会长什么样。身份对不上的旧 Figure 就是过期的。

    导出重放的复用键（`app._ReplayHolder`）。池键之外的项与 `acquire` 的复用判据、`safe_spec` 的入参
    同一批出处——那两处加了维度，这里也要加。脚本与数据文件的内容不在这里，由调用方按回执核。
    """
    python, source = resolve_worker_python(figures_dir, script=script_name)
    return (
        _worker_key(figures_dir, script_name, artifact_source, run),
        entry,
        python,
        source,
        projectenv.environment_generation(python),
        launcher_mod.context_key(python),
        rootenv.generation_of(_overlay_for(figures_dir, python, None)),
        workdir.mode_for(figures_dir),
        inputremap.generation(figures_dir),
        pathignore.paths_for(figures_dir),
        registry.stem_aliases_for(figures_dir, script_name),
        projectreplica.wanted(),
    )


def _roots_kw(write_roots) -> dict:
    """没装绊线时调用形状与 #898 之前一致（替身 / 旧签名的 `_worker_key` 不认识第五个参数）。"""
    return {} if write_roots is None else {"write_roots": write_roots}


def _worker_base(
    figures_dir, script_name, artifact_source=None, run=None, write_roots=None, *, task=None
):
    slug = (
        ("task-chart-" + cache_digest(figures_dir))
        if task
        else _cache_slug(figures_dir, script_name)
    )
    identity = figcapture.selected_artifact_key(artifact_source)
    slug = f"{slug}-artifact-{identity}" if identity else slug
    slug = f"{slug}-run-{run.key}" if run is not None else slug
    slug = f"{slug}-{run_env}" if not task and (run_env := runenv.key(figures_dir)) else slug
    return ENGINE_CACHE / (
        f"{slug}-{execspec.write_roots_key(write_roots)}" if write_roots is not None else slug
    )


#: 一次性 worker（`one_shot()`）正在用的缓存目录。它们**不在池里**，
#: `prune_engine_cache()` 却按 ENGINE_CACHE 的顶层目录清理——不登记的话，
#: 一次写回的干净重放正跑到一半，目录可能被后台清理线程整个删掉。
_oneshot_bases: set[str] = set()
_lock = threading.Lock()

# ---------------------------------------------------------------------------
# 取会话分段计时 + 渲染池健康摘要（TVM-Y37X：`worker_get_ms` 混了一堆事，分不出 28 秒卡在哪）
# ---------------------------------------------------------------------------
#: 取会话各子段的**闭集**字段名（毫秒）。只有进过那一段才有键：热路径只会出现 `resolve_python_ms` /
#: `pool_wait_ms`，其余都是冷启动才有的段。`app` 把它们加进渲染响应的 `timings`（`worker_get_ms` 原样不变）。
ACQUIRE_SEGMENTS = (
    "resolve_python_ms",  # 解析项目该用的解释器（含构造函数里的那一次）
    "env_decide_ms",  # 首开环境决定 / 体检（ENVIRONMENT_DECIDERS）
    # 下面五段是 `resolve_python_ms` / `env_decide_ms` 里面的**子段**（嵌套，不可与父段相加；并发探测时它们互相重叠），
    # 只在真起了那个探测（缓存未命中）时才有键：拆首开那 1~2 秒花在哪个子进程上。
    "probe_matplotlib_ms",  # 解释器体检 `import matplotlib`（`_has_matplotlib`）
    "probe_facts_ms",  # 目标环境事实探测（`depplan.target_facts`）
    "probe_base_python_ms",  # 基础解释器探测（`import venv`，`managedenv.base_python`）
    "probe_login_shell_ms",  # 问用户登录 shell 的 python（macOS / Linux）
    "probe_user_envs_ms",  # 用户环境发现整体（含 Conda / pyenv / Windows 注册表；登录 shell 命中预取缓存后只剩其余部分）
    "launcher_prewarm_ms",  # Conda 激活捕获（锁外）
    "project_copy_ms",  # 备项目副本（锁外，ADR 0255；默认关时没有）
    "watch_sync_ms",  # 新会话前的项目监视同步（COLD_ACQUIRE_OBSERVER）
    "retire_wait_ms",  # 等旧会话确认关闭
    "pool_wait_ms",  # 等池锁（别的线程可能正持着它在起会话）
    "spawn_gate_ms",  # 起会话前的工作目录门 / 依赖门
    "env_probe_ms",  # environment_generation / env_state_of / context_key
    "fingerprint_ms",  # 脚本指纹 + 改指表快照
    "spawn_ms",  # Python 池：子进程 Popen（含 Conda 激活环境拼装）
    "handshake_ms",  # workerd：open_session 握手（解释器冷启动 + import）
    "preloaded_handshake_ms",  # 上一段里实际接手启动预加载进程的那次往返；未命中就没有
    "evict_ms",  # LRU 淘汰段
)
_TRACE = threading.local()

#: 取会话里用户看得懂的两个阶段（#479）：哪些子段算「找运行环境」，哪些算「启动 Python」。
#: 只看段名、不看耗时；没列出的段（等池锁、指纹、淘汰…）不改阶段。阶段只前进不后退，由观察者自己保证。
STAGE_ENVIRONMENT = "environment"
STAGE_STARTING = "starting"
ACQUIRE_STAGE_OF = {
    "resolve_python_ms": STAGE_ENVIRONMENT,
    "env_decide_ms": STAGE_ENVIRONMENT,
    "launcher_prewarm_ms": STAGE_ENVIRONMENT,
    "spawn_ms": STAGE_STARTING,
    "handshake_ms": STAGE_STARTING,
}


@contextlib.contextmanager
def stage_observer(callback: Callable[[str], None]):
    """在本线程这段代码里取会话时，每进入一个有阶段的子段就回调一次阶段名（#479）。

    渲染端点据此把「准备中」细分成找环境 / 启动 Python 发给界面。回调在取会话的线程上同步执行，
    **只许做轻活**（发一条 SSE）；它抛异常不影响取会话。嵌套时内层覆盖外层，退出后复原。
    """
    outer = getattr(_TRACE, "stage_cb", None)
    _TRACE.stage_cb = callback
    try:
        yield
    finally:
        _TRACE.stage_cb = outer


def _note_stage(name: str) -> None:
    stage = ACQUIRE_STAGE_OF.get(name)
    cb = getattr(_TRACE, "stage_cb", None)
    if stage is None or cb is None:
        return
    try:
        cb(stage)
    except Exception:  # noqa: BLE001 — 进度通知坏了不能拖垮取会话
        LOG.debug("取会话阶段回调失败（%s）", name, exc_info=True)


@contextlib.contextmanager
def _seg(name: str):
    """把这一段的耗时累进本线程当前 `acquire()` 的分段表；不在 `acquire` 里（one_shot、测试直接构造）什么都不做。

    进入有阶段的子段时顺带通知本线程的 `stage_observer`（与是否在 `acquire` 里无关）。"""
    _note_stage(name)
    cur = getattr(_TRACE, "cur", None)
    if cur is None:
        yield
        return
    t0 = time.perf_counter()
    try:
        yield
    finally:
        cur[name] = cur.get(name, 0.0) + (time.perf_counter() - t0) * 1000


segment = _seg  # 给别的模块（deprepair）在自己的探测外面记子段用；不在 acquire 里什么都不做


def _timed_probe(name: str):
    """装饰器：函数每次被调用都把耗时记进子段 `name`（调用方保证只在真探测时才调它）。"""

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            with _seg(name):
                return fn(*args, **kwargs)

        return wrapper

    return deco


def run_probes_concurrently(*thunks):
    """并发跑若干互不依赖的探测，回各自结果（按传入顺序）。**结果与异常和依次串行跑逐项对得上**：

    * 全部跑完才返回 / 抛出；多个失败时抛**传入顺序里最靠前**的那个（串行时它先出，后面的根本不会跑）；
    * 第一个探测在调用线程里跑，其余各起一条守护线程，并带上调用线程的取会话分段表（子段照常记）；
    * 以下情况退回串行、不起任何线程：只有一个探测；池锁正被持着（不在持锁时起线程去等可能要它的东西）；
      调用线程在 `launcher.no_capture()` 里（该标记是线程局部的，新线程继承不了）；
    * 每个探测各自的超时预算不变，总耗时 ≈ 最长的那个而不是总和。
    调用方负责只在「缓存未命中、真要探」时才调用：命中缓存的热路径一行都不多跑。"""
    if len(thunks) < 2 or _lock.locked() or getattr(launcher_mod._no_capture, "on", False):
        return tuple(t() for t in thunks)
    cur = getattr(_TRACE, "cur", None)
    results: list = [None] * len(thunks)
    errors: list = [None] * len(thunks)

    def run(i: int, inherit: bool) -> None:
        if inherit:
            _TRACE.cur = cur
        try:
            results[i] = thunks[i]()
        except BaseException as exc:  # noqa: BLE001 — 原样带回调用线程按顺序抛
            errors[i] = exc

    threads = [
        threading.Thread(target=run, args=(i, True), daemon=True, name="tavotto-probe")
        for i in range(1, len(thunks))
    ]
    for t in threads:
        t.start()
    run(0, False)
    for t in threads:
        t.join()
    for exc in errors:
        if exc is not None:
            raise exc
    return tuple(results)


@contextlib.contextmanager
def _pool_lock():
    """`with _lock:` 加「等锁」计时。"""
    with _seg("pool_wait_ms"):
        _lock.acquire()
    try:
        yield
    finally:
        _lock.release()


#: 会话重建原因（`acquire` 的 `why`）→ 诊断里的稳定码；不在表里的一律 `other`，不让自由字符串出门。
_REBUILD_REASON_CODES = {
    "已死": "dead",
    "入口已变": "entry_changed",
    "渲染解释器已变": "interpreter_changed",
    "环境代已变": "env_generation_changed",
    "改指表已变": "remap_changed",
    "叠加环境已变": "overlay_changed",
    "副本已用过": "replica_used",
}
COLD_START_RING = 8
_health_lock = threading.Lock()
_health = {"created": 0, "evicted": 0, "seq": 0}
_cold_starts: collections.deque = collections.deque(maxlen=COLD_START_RING)


def _record_health(*, created: bool, evicted: int, cause: str, segments: dict) -> None:
    if not created and not evicted:
        return
    with _health_lock:
        _health["evicted"] += evicted
        if created:
            _health["created"] += 1
            _health["seq"] += 1
            _cold_starts.append(
                {
                    "seq": _health["seq"],
                    "at": time.time(),
                    "cause": cause,
                    "timings": {
                        k: round(segments[k], 1) for k in ACQUIRE_SEGMENTS if k in segments
                    },
                }
            )


def acquire_mark() -> int:
    """本线程已完成的 `acquire()` 次数；渲染入口取会话前取一次，之后据此判断「这次取会话是不是真经过池」。"""
    return getattr(_TRACE, "count", 0)


def acquire_timings(mark: int, worker) -> dict:
    """`mark` 之后本线程最近一次 `acquire()` 的分段毫秒（闭集字段，保留一位小数）。

    没经过池（原生会话、测试替身）或最近一次取到的不是 `worker` → 空字典，绝不把上一次的段算到这次头上。"""
    last = getattr(_last_acquired, "result", None)
    if getattr(_TRACE, "count", 0) == mark or last is None or last[0] is not worker:
        return {}
    segs = getattr(_TRACE, "last", None) or {}
    return {k: round(segs[k], 1) for k in ACQUIRE_SEGMENTS if k in segs}


def health_snapshot() -> dict:
    """渲染池健康摘要（内存里的计数器 + 最近 `COLD_START_RING` 次冷启动的分段；不含脚本名 / 路径，不写盘）。

    池锁被别的线程占着（正在起会话）时不等它：`alive` 记 None、`lock_busy` 记 True——这本身就是证据。"""
    got = _lock.acquire(timeout=0.5)
    if got:
        try:
            alive = sum(1 for w in _workers.values() if w.alive())
            pending = sum(map(len, _pending_retirements.values()))
        finally:
            _lock.release()
    else:
        alive = pending = None
    now = time.time()
    with _health_lock:
        recent = [
            {
                "seq": c["seq"],
                "age_s": max(0, int(now - c["at"])),
                "cause": c["cause"],
                "timings": dict(c["timings"]),
            }
            for c in _cold_starts
        ]
        created, evicted = _health["created"], _health["evicted"]
    return {
        "max_alive": max_alive(),  # 锁外取（macOS 读内存是子进程）
        "alive": alive,
        "pending_retirements": pending,
        "lock_busy": not got,
        "sessions_created": created,
        "lru_evictions": evicted,
        "recent_cold_starts": recent,
    }


#: 空 patch 列表的规范哈希（`last_patch_hash` 的初值：刚 build 完的 figure
#: 就是「一条 override 都没应用」的状态）。
_EMPTY_PATCH_HASH = patchspec.patch_hash([])


def _script_inputs_of(resp: dict) -> list:
    """build 响应里的 `script_inputs`（ADR 0099）；老 worker 没带就是空表。"""
    items = resp.get("script_inputs")
    return [dict(r) for r in items if isinstance(r, dict)] if isinstance(items, list) else []


def _runtime_of(resp: dict) -> dict | None:
    """build 响应里的 worker 自报（ADR 0053）。不是对象就当没报。"""
    rt = resp.get("runtime") if isinstance(resp, dict) else None
    return dict(rt) if isinstance(rt, dict) else None


def peek(
    script_name: str, figures_dir: str | Path, run=None, *, artifact_source=None, write_roots=None
):
    """池里**现在**有没有这个脚本的活会话——只读，不建、不复用判定、不淘汰。

    `get()` 的副作用（重建 / LRU）在这里一个都不发生；回来的可能是没 build 的
    会话（正在冷启动）。给准备接口回答「现有 runtime 正在运行」（ADR 0053）用：
    它要的是事实，不是一条新会话。
    """
    key = _worker_key(figures_dir, script_name, artifact_source, run, **_roots_kw(write_roots))
    with _lock:
        w = _workers.get(key)
        return w if w is not None and w.alive() else None


def control_plane_of(worker) -> str:
    """这条会话实际走的控制面（回执的 `control_plane`）。"""
    declared = getattr(worker, "control_plane", None)
    if isinstance(declared, str) and declared:
        # 桌面拥有的 native 会话（`nativesession.NativeSession`，Worker-like）自己声明（P07）；nativesession
        # import pool，这里不能反向 import 它
        return declared
    return "workerd" if isinstance(worker, WorkerdWorker) else "python_pool"


def stem_patch_hash(worker, stem: str) -> str:
    """`worker` 上**这个 stem** 最后应用的那组 patches 的规范哈希。

    必须按 stem 问，不能只看 worker 级的 `last_patch_hash`：池键是
    `(figures_dir, script_name)`、**不含 stem**，一个脚本登记多个 stem 时
    它们共用同一条会话（`examples/figures` 里的 `fig2.py` 就登记了
    `Fig2_yield` 与 `Fig2_correlation` 两个）。只看 worker 级的话，先改完
    A 再对 B 点「更新原图」，只要两次 patches 的哈希碰巧相同（最常见的就是
    两边都是空列表），写回自检就会拿 **A 的热态 manifest** 去和 B 的重放
    结果比——而那道校验正是「热态所见 == 写进文件的」这条不变式的最后一道
    防线，比错了要么误报 409、要么把真实分歧放过去。

    **账本里有记录就以它为准，不再看 `built`。** `built` 是包装对象的记账，
    而 workerd 那条路的透明重开（`_call` 撞上 `unknown_session` → `_open()`
    → 重试）会把它置回 False——即便重试的那次 render 成功了、这个 stem 的
    哈希也已经记下。拿 `built` 当前置条件的话，那次成功的热态会被当成「没有
    基准」，写回于是悄悄降级成 `fresh_only`，跳过热态与重放的分歧比对——
    而那正是这道校验存在的全部意义。

    账本里没有记录时才轮到 `built` 说话：build 过 = 这个 stem 就是脚本原样
    （空 patch 列表）；没 build 过 = 压根没有基准（回空串）。
    """
    by_stem = getattr(worker, "last_patch_hash_by_stem", None)
    if by_stem is None:  # 没有按 stem 账本的实现（假件）
        return getattr(worker, "last_patch_hash", "")
    if stem in by_stem:
        return by_stem[stem]
    return _EMPTY_PATCH_HASH if getattr(worker, "built", False) else ""


def _merge_timings(resp: dict, queue_wait_ms: float, total_ms: float) -> dict:
    """把控制面自己的两段计时并进 worker 回来的 `timings`。

    分工：worker 的那几个数说的是「进了 worker 之后各阶段花了多少」
    （`script_build_ms` / `patch_apply_ms` / `canvas_draw_ms` / `manifest_ms`），
    这里补的两个是**父进程视角**——

    * `queue_wait_ms`：请求发出去之前排了多久。Python 池里就是抢 `w.lock` 的
      时间（同一会话上一次渲染没跑完，后来的全堵在这儿），workerd 那边由它
      自己的合并队列体现（口径差异见 ADR 0004）。
    * `total_ms`：父进程看到的整次往返。

    `total_ms − queue_wait_ms −（worker 各阶段之和）` 就是协议与管道的开销——
    没有这两个数，一次「慢」到底慢在排队、渲染还是序列化上永远说不清。
    worker 已经给出的键**一律不覆盖**：那是它那一侧的事实。
    """
    got = resp.get("timings")
    timings = dict(got) if isinstance(got, dict) else {}
    timings.setdefault("queue_wait_ms", round(queue_wait_ms, 3))
    timings["total_ms"] = round(total_ms, 3)
    resp["timings"] = timings
    return resp


def _fold_build_timings(resp: dict, build: dict | None) -> dict:
    """把「顺带触发的那次 build」的计时并进本次响应。

    协议里 build 与 render 是两条命令（`ensure_built()` 单独发一条），但用户
    等的是**一次**渲染：冷启动那一下的几十秒全在 build 里。不并过来的话，
    响应里只剩十几毫秒的 apply/draw——读数与体感对不上的性能数据比没有更糟。

    build 的往返总时长单列 `build_total_ms`，**不去改 render 自己的
    `total_ms`**：后者的定义是「这条 render 请求的往返」，混进别的命令就没法
    再和热态那些数放在一列里比。
    """
    if not build:
        return resp
    timings = resp.setdefault("timings", {})
    for key in (
        "script_exec_ms",
        "script_build_ms",
        "build_prepare_ms",
        "build_capture_ms",
        "build_instrument_ms",
        "build_record_ms",
    ):
        if key in build:
            timings[key] = build[key]
    if "total_ms" in build:
        timings["build_total_ms"] = build["total_ms"]
    return resp


def _note_external_modules(worker, source, *, failed: bool) -> None:
    """worker 这次运行从项目外加载的本地模块（`external_modules`，诊断包「脚本源码」用）→ 持久记录。
    成功：以这次为准（没有就清掉）；失败：只在带了才记（敏感运行的错误信封被白名单剥掉了它，不当作「没有」）。
    永不抛——记录只是诊断的辅助。"""
    try:
        # 取走就丢：这些是项目外的绝对路径，`err.extra` / 响应是诊断、投影、遥测读得到的那一份，不留（与
        # `unreadable_folder_private` 同一纪律）；只进应用数据目录里的持久记录，出门要等用户勾「脚本源码」
        mods = source.pop("external_modules", None) if isinstance(source, dict) else None
        if failed and not mods:
            return
        diagexternal.note(
            getattr(worker, "figures_dir", ""), getattr(worker, "script_name", ""), mods
        )
    except Exception:  # noqa: BLE001
        pass


def _norm_dir(figures_dir: str | Path) -> str:
    """池键里的项目标识：解析成绝对路径，大小写不敏感的**卷**上统一小写。

    按卷探测而不是按 `os.name` 判（macOS 的 APFS 同样大小写不敏感）——
    与 `app._project_id()` 共用 `config.normalize_path_identity`，两边分头
    判断的话，一个认为是同一个项目、另一个认为是两个，池与写回基线对不上。
    """
    try:
        p = str(Path(figures_dir).expanduser().resolve())
    except OSError:
        p = str(figures_dir)
    return config.normalize_path_identity(p)


#: 公开别名。`engine/project_watch.py` 的 watcher 注册表用同一个键——三处
#: （池、watcher、`app._project_id`）分头判断的话，一个认为是同一个项目、
#: 另一个认为是两个。
norm_dir = _norm_dir


def _next_generation(key: tuple[str, ...]) -> int:
    """该池键的下一代序号（从 1 开始，每重建一次 +1，进程内单调）。"""
    with _gen_lock:
        gen = _generations.get(key, 0) + 1
        _generations[key] = gen
        return gen


def cache_digest(figures_dir: str | Path) -> str:
    """项目 → 缓存目录名前缀（8 位 sha1）。`_cache_slug` 与「这个项目有哪些会话目录」
    （诊断包只带当前项目的 worker.log）的**唯一出处**——两处各算一遍就会有一天对不上。"""
    return hashlib.sha1(_norm_dir(figures_dir).encode("utf-8")).hexdigest()[:8]


def _cache_slug(figures_dir: str, script_name: str) -> str:
    """Keep different script keys separate even in the same project.

    Replacing punctuation or truncating a path can give two workers the same
    directory. The second writer can then change the first worker's SVG,
    manifest, sandbox, and exports even when the pool keys are different.
    """
    # Retain the project prefix used for log discovery. Use the same full
    # script identity as the pool before filesystem case or separator folding.
    project = _norm_dir(figures_dir)
    identity = (project + "\0" + script_name).encode("utf-8", "surrogatepass")
    return f"{cache_digest(project)}-{hashlib.sha256(identity).hexdigest()[:24]}"


def script_sha1(figures_dir: str, script_name: str) -> str:
    """脚本文件当前内容的 sha1（读不到回空串）。

    worker 是在 spawn 那一刻把脚本 import 进内存的，之后脚本再被改（AI 桥改图、
    用户自己编辑）这条会话仍跑着旧代码——mtime watcher 有 2 秒轮询窗口。写回是
    **覆盖用户原件**的动作，那个窗口必须关死：写回前重算一次，与 spawn 时记下的
    对不上就阻断。
    """
    h = hashlib.sha1()
    try:
        with open(str(Path(figures_dir) / script_name), "rb") as f:
            for chunk in iter(lambda: f.read(1 << 16), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


class WorkerError(RuntimeError):
    def __init__(self, message: str, traceback_text: str = "", code: str = "", module: str = ""):
        super().__init__(message)
        self.traceback_text = traceback_text
        # 机器可读的原因；前端据此换成对应的引导界面而不是干甩一段错误文字
        self.code = code
        # code == "missing_dependency" 时是缺的那个模块名
        self.module = module
        #: 哪个脚本报的（missing_dependency 时由 `_error_of` 填）。依赖修复
        #: 按 (项目, 脚本) 记轮次、按脚本所在目录找依赖声明，都要它。
        self.script_name = ""
        #: 报错那条会话的解释器来源（`SOURCE_*`；`_build_with` 在 build 失败时填，诊断包的缺依赖
        #: 现场据此说「当时是内置环境还是用户的环境缺的」）。不知道时空串。
        self.python_source = ""
        #: worker 错误信封里多带的字段（`known` / `exit_code` / 退出状态 `exit`…），
        #: 两条控制面都往这里放——上层按键取，不必知道是哪条控制面给的。
        self.extra: dict = {}
        #: 数据找不到（ADR 0106）时弹窗的结构化载荷（`inputremap.payload_for`）；没有就是 None。
        self.missing_input: dict | None = None
        #: 沙盒 cwd 下运行时落空的相对探路调用、而脚本目录里找得到（#1254）：「在脚本目录里运行」的引导载荷
        #: （`workdir.probe_hint`，与首开的确认框同形）。只诊断：不是 `confirmation`（那是起会话前要先答的门）。
        self.workdir_hint: dict | None = None
        #: 缺依赖的去向（`INSTALL_ROUTE_*`），只在 `missing_dependency` 时有意义。这里（池层）认得出
        #: 「标准库缺了 / 不支持当前系统」；「装得了 / 装不了」要查可信解析，由 app 层 / 准备会话补上。空 = 池层不知道。
        self.install_route = ""
        #: code == "engine_files_incomplete" 时缺的那个 Tavotto 引擎模块名（自家名字，不涉及隐私）。
        self.engine_module = ""


def _check_lru_ownership(worker) -> None:
    # Only eviction before dispatch is safe to repeat. A stale supervisor
    # id must never go through unknown_session and start a detached worker.
    if getattr(worker, "_evicted", False) is True:
        err = WorkerError("同时在画的图太多，这张还没开始画，再试一次就好。", code="session_dead")
        err.extra = {"evicted": True}
        raise err


#: 「用户能据此做点什么」的两类 worker 错误码：脚本要输入而没人能答 / 等到超时（ADR 0099）；
#: 脚本自己的参数解析器退出了（T03）。
INPUT_ERROR_CODES = ("script_needs_input", "script_input_timeout")
ARGUMENTS_ERROR_CODE = "script_needs_arguments"

#: 本地错误详情里 traceback 保留的字符数上限（保尾部：最后几帧才是脚本自己出错的地方）。
#: 完整日志仍在 worker.log；这个上限只防报告体积失控。
LOCAL_TRACEBACK_LIMIT = 20000


def recovery_params(exc: "WorkerError") -> dict:
    """worker 错误里**用户据以恢复**的稳定字段（错误转换合同的一份；渲染端点、试运行探测、准备会话共用）。

    只带类别、个数与脚本自己的提示文字，**从不带参数值**：

    * 输入类：`prompt`（脚本 `input()` 的提示原文）+ `reason`（为什么没人能答，闭集 `inputbroker.REASONS`）。
    * `script_needs_arguments`：`argv_count`（用户给了精确 token 才有）+ `parse_kind`（worker 有 argparse 的
      实际证据才有）。数值一律是字符串——那是已发布的线格式。
    * TeX 工具链（`texdiag.ERROR_CODES`）：`command` / `file` / `line`，有才带。
    * `script_source_missing`：`script`（脚本文件名，不是路径）。
    * `script_error`：出错现场 `exception`（异常类型名）、`line`（用户脚本里的行号，字符串）与 `excerpt`
      （`[{n, text}]`，出错行前后各 2 行，至多 5 行）；worker 认不出的键不带。**`excerpt` 是用户源码，只进本机
      界面**：遥测与诊断包逐字段挑选、从不读 `params`；敏感运行 worker 就不给它（`_attach_local_detail` 再兜一道）。
    * 其余码：空（不为凑形状捏造字段）。
    """
    extra = getattr(exc, "extra", None) or {}
    if exc.code in INPUT_ERROR_CODES:
        params = {"prompt": str(extra.get("prompt") or "")}
        if extra.get("reason") in inputbroker.REASONS:
            params["reason"] = extra["reason"]
        # 读取方式（闭集）：getpass 的首问没人能答时 reason 是 no_interactive_client，口令性质只在这里（Codex #973）
        from .scriptinput import KINDS as _INPUT_KINDS

        if extra.get("input_kind") in _INPUT_KINDS:
            params["input_kind"] = extra["input_kind"]
        return params
    if exc.code in texdiag.ERROR_CODES:
        # TeX 工具链（`texdiag`）：缺的命令 / 文件名（白名单清洗过）与 LaTeX 的那一行 `! …`
        return texdiag.params_of(extra.get("tex"))
    if exc.code == IMPORT_FOLDER_ABI_CODE:
        # 显示名（相对项目的路径或目录名，不是绝对路径）+ 目录里扩展的 ABI 与当前解释器的版本；`ignore_token` 是不透明的
        # 服务端令牌（`pathignore`），前端凭它请求「跳过这个文件夹」，它不是路径、也推不出路径
        fact = extra["foreign_abi_folder"]
        params = {k: str(fact[k]) for k in ("folder", "abi", "current")}
        if fact.get("ignore_token"):
            params["ignore_token"] = str(fact["ignore_token"])
        return params
    if exc.code == IMAGE_FORMAT_MISMATCH_CODE:
        # 格式名（闭集）+ 扩展名 + 项目相对的显示名（敏感运行里与 token 有关就没有）；不是路径
        fact = extra["image_format_mismatch"]
        params = {k: str(fact[k]) for k in ("claimed", "actual", "ext")}
        if fact.get("file"):
            params = {"file": str(fact["file"]), **params}
        return params
    if exc.code == OS_POLICY_BLOCKED_CODE:
        # 错误号 + 策略类别（闭集）+ 已过形状关的顶层模块名（可能没有）；不是路径、不是系统文案
        fact = extra["os_policy_block"]
        params = {"policy": str(fact["policy"]), "winerror": str(int(fact["winerror"]))}
        if fact.get("module"):
            params["module"] = str(fact["module"])
        return params
    if exc.code == IMPORT_FOLDER_UNREADABLE_CODE:
        # 只有目录名（不是路径）；缺了就不发这个码（`unreadable_folder_error`）。`repair_token` 是不透明的服务端令牌
        # （`folderrepair`，仅 Windows 才有），前端凭它请求「修复权限」；它不是路径、也推不出路径
        fact = extra["unreadable_folder"]
        params = {"folder": str(fact["folder"])}
        if fact.get("repair_token"):
            params["repair_token"] = str(fact["repair_token"])
        return params
    if exc.code == figcapture.EXPORT_RASTER_TOO_LARGE_CODE:
        # 宽 / 高 / 上限都是整数事实，没有路径与内容；缺字段（旧 worker 之类）就不捏造
        return {k: int(extra[k]) for k in ("width", "height", "max_pixels") if k in extra}
    if exc.code == SCRIPT_SOURCE_MISSING_CODE:
        # 只有脚本的文件名（不是路径）：worker 给的 `self.script.name`，旧 worker 没带就退回报错会话登记的脚本名；
        # 都没有就不捏造
        raw = str(extra.get("script") or getattr(exc, "script_name", "") or "")
        name = raw.replace("\\", "/").rsplit("/", 1)[-1]
        return {"script": name} if name else {}
    if exc.code == SCRIPT_ERROR_CODE:
        return _script_site_params(extra.get("script_site"))
    if exc.code == ARGUMENTS_ERROR_CODE:
        params = {}
        if extra.get("argv_count"):
            params["argv_count"] = str(int(extra["argv_count"]))
        if extra.get("parse_kind"):
            params["parse_kind"] = str(extra["parse_kind"])
        return params
    return {}


#: `script_error` 现场里 `excerpt` 的形状上限（worker 已按同一组数字截过；这里是父进程再核一次，不信线上的任何东西）
SCRIPT_SITE_EXCERPT_LINES = 5
SCRIPT_SITE_LINE_CHARS = 200
_SCRIPT_SITE_EXCEPTION = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


def _script_site_params(fact: object) -> dict:
    """worker 的 `script_site` 事实 → `script_error` 的恢复字段（形状关；缺了 / 不合形状的键不带）。"""
    if not isinstance(fact, dict):
        return {}
    params: dict = {}
    name = fact.get("exception")
    if isinstance(name, str) and _SCRIPT_SITE_EXCEPTION.fullmatch(name):
        params["exception"] = name
    line = fact.get("line")
    if isinstance(line, int) and not isinstance(line, bool) and line > 0:
        params["line"] = str(line)
        rows = fact.get("excerpt")
        if isinstance(rows, list):
            excerpt = [
                {"n": row["n"], "text": row["text"][:SCRIPT_SITE_LINE_CHARS]}
                for row in rows[:SCRIPT_SITE_EXCERPT_LINES]
                if isinstance(row, dict)
                and isinstance(row.get("n"), int)
                and not isinstance(row.get("n"), bool)
                and isinstance(row.get("text"), str)
            ]
            if excerpt:
                params["excerpt"] = excerpt
    return params


def traceback_tail(text: str | None, limit: int = LOCAL_TRACEBACK_LIMIT) -> tuple[str, bool]:
    """`(traceback 尾部, 是否被截断)`。空白 traceback 回 `("", False)`。"""
    tb = (text or "").strip()
    if len(tb) <= limit:
        return tb, False
    return tb[-limit:], True


#: 脚本跑完了、一张图都没捕获到，而调用方要的 stem 在注册表里登记过。worker
#: 那边它只是一个普通 `unknown_stem`（`known == []`），但对用户是完全不同的
#: 一件事：脚本自己多半已经说了为什么（「文件未找到」「没有数据，无法绘图」），
#: 那几行就在 worker.log 里——报「stem 不存在」等于把答案藏起来。
NO_FIGURES_CODE = "no_figures_captured"
#: 同上，但脚本**一个字都没打印**。分成两个 code 而不是往 `traceback_text` 里塞
#: 一句占位：占位是界面文案，得跟界面语言走；traceback 区只放脚本自己的输出。
NO_FIGURES_SILENT_CODE = "no_figures_captured_silent"


def _contained_log(path: Path, root: Path | None) -> str | None:
    """worker.log 的路径钉在 `root`（默认 `ENGINE_CACHE`）之内，回 realpath；越界回 None。

    路径由 (项目, 脚本) 经 `_cache_slug` 拼出来，脚本名来自 HTTP 请求：
    `_cache_slug` 已用摘要代替脚本路径，但「算出了摘要」与「用的是摘要」
    是两件事——读之前按真身判一次包含（CodeQL py/path-injection 认的正是
    realpath + 前缀这一对，与 `ai_agents.validate_executable` 同一套闸）。
    池里的会话与 `one_shot()` 的重放目录都在 `ENGINE_CACHE` 下；单测的临时
    目录显式传 `root`。
    """
    try:
        real = os.path.realpath(path)
        real_root = os.path.realpath(root if root is not None else ENGINE_CACHE)
    except (OSError, ValueError):
        return None
    if not real.startswith(real_root + os.sep):
        return None
    return real


def _log_size(path: Path, root: Path | None = None) -> int:
    real = _contained_log(path, root)
    if real is None:
        return 0
    try:
        return os.stat(real).st_size
    except OSError:
        return 0


#: worker.log 旁边记「这一代从哪个字节开始」的文件。`_log_offset` 只活在进程内存里，而
#: 诊断包是另一个时刻、另一段代码读同一个文件——没有这个边界它会把上一代的 traceback
#: 当成这一代的，新一代一个字没写就死时 `empty` 还报 False（评审 #443 第十四轮）。
#: 两条控制面都在 Python 里量这个数，所以只写这一处。
LOG_GENERATION_FILE = "worker.log.start"


def start_log_generation(log_path: Path) -> int:
    """spawn 之前量 worker.log 现在多大 = 这一代的起点，并落盘给诊断包读。

    写不进去（只读介质）不影响渲染：诊断包那边读不到就按 0 算，退化成老行为。
    文件的 mtime 顺带告诉诊断包「这个目录最近有过一次 spawn」——worker 一个字没写
    就死时 worker.log 的 mtime 不会动，只按它排「最近三份」会漏掉刚失败的那一份。
    """
    try:
        offset = os.stat(log_path).st_size
    except OSError:
        offset = 0  # 还没有日志：这一代从 0 开始
    try:
        (log_path.parent / LOG_GENERATION_FILE).write_text(str(offset), encoding="utf-8")
    except OSError:
        pass
    return offset


def log_generation_start(log_path: Path) -> int:
    """诊断包读：这一代从哪个字节开始。没有 / 不合法 / 比文件还大（日志被清过）→ 0。"""
    try:
        raw = (log_path.parent / LOG_GENERATION_FILE).read_text(encoding="utf-8").strip()
        offset = int(raw)
        size = os.stat(log_path).st_size
    except (OSError, ValueError):
        return 0
    return offset if 0 <= offset <= size else 0


def _log_tail_from(path: Path, offset: int, n: int = 30, *, root: Path | None = None) -> str:
    """worker.log 里**这一代**的最后 `n` 行。

    日志按 (项目, 脚本) 落在稳定目录里、两条控制面都是 append 模式：不记
    偏移的话，这一代什么都没打印时读到的是上一代的尾巴，陈旧诊断被当成这次
    失败的原因。按字节读、**按 UTF-8 解码**（worker 把 stderr 钉成了 UTF-8）
    ——`read_text()` 不带 encoding 在 cp936 的 Windows 上会把中文与 `µ` 读成
    乱码，而这段文本正是要给用户看的。
    """
    real = _contained_log(path, root)
    if real is None:
        return ""
    try:
        with open(real, "rb") as f:
            data = f.read()
    except OSError:
        return ""
    text = data[max(0, offset) :].decode("utf-8", errors="replace")
    return "\n".join(text.splitlines()[-n:])


_MODULE_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,99}")
_MISSING_RE = re.compile(r"No module named ['\"]([\w.]+)['\"]")


def _explain_empty_capture(err: "WorkerError", script_name: str, known, log_tail: str):
    """`unknown_stem` 且 **`known == []`** → 换成 `no_figures_captured`，带上脚本自己的输出。

    只认**显式为空的列表**：`known` 缺失（老 worker / 精简错误体）分不清
    「一张都没有」和「没告诉我」，那时维持原样——把一个普通的 stem 拼错
    报成「脚本没出图」是另一种误导。脚本输出走 `traceback_text`：前端的
    错误块本来就有一个折叠区显示它，不用新造一块。
    """
    if err.code != "unknown_stem" or not (isinstance(known, list) and not known):
        return err
    tail = log_tail.strip()
    if tail:
        out = WorkerError(
            f"{script_name} 跑完了，但没有产生任何图：没有留下 "
            "pyplot Figure。展开下面的输出看它自己说了什么——多半是数据文件没找到，"
            "或分析在画图之前就结束了。",
            tail,
            code=NO_FIGURES_CODE,
        )
    else:
        # 一个字都没打印：没有可展开的东西，也不造一句占位塞进 traceback 区
        out = WorkerError(
            f"{script_name} 跑完了，但没有产生任何图，也没有任何输出：没有留下 pyplot Figure。",
            "",
            code=NO_FIGURES_SILENT_CODE,
        )
    out.extra = getattr(err, "extra", {}) or {}
    out.script_name = script_name
    return out


#: worker 侧 `worker.MISSING_INPUT` 的镜像（Flask 进程不 import worker.py）。
MISSING_INPUT_CODE = "missing_input"
#: worker 侧 `worker.SCRIPT_ENTRY_MISSING` 的镜像：登记的入口函数在脚本里已经不存在（TVD-CHR5）。
SCRIPT_ENTRY_MISSING_CODE = "script_entry_missing"
#: worker 侧 `worker.SCRIPT_SOURCE_MISSING` 的镜像：脚本文件本身不在了（不是缺依赖包）。
SCRIPT_SOURCE_MISSING_CODE = "script_source_missing"
#: worker 侧 `worker.SCRIPT_EXITED` 的镜像：脚本自己 `sys.exit(...)`——最常见的是先 `exists()` 判空
#: 再退出（「找不到数据」），与「跑完没出图」一样只挂静态那部分（ADR 0106 §一.3）。
SCRIPT_EXITED_CODE = "script_exited"
#: worker 侧 `worker.FILE_OPERATION_BLOCKED` 的镜像（P01a）：safe 的守卫拦下了脚本的关键文件操作、
#: 脚本随后又观察了受影响的路径——结果可能与直接 Python 不同，不是完整成功。
FILE_OPERATION_BLOCKED_CODE = "safe_file_operation_blocked"
#: worker 侧 `worker.WRITE_OUTSIDE_ROOTS`（= `writetripwire.CODE`）的镜像（#898）：MCP 来源的 safe 运行里脚本想写授权根
#: 之外。**不进** `execpolicy.BLOCKED_CODES`（不触发换 native 重跑——native 没有绊线，换过去等于放行）。
WRITE_OUTSIDE_ROOTS_CODE = "write_outside_roots"


def file_operation_blocked_params(extra: dict | None) -> dict[str, str]:
    """`safe_file_operation_blocked` 给界面 / HTTP / 探测的 params（全是字符串、没有路径）。

    `operations` 是被拦下操作的名字（`os.replace, shutil.move`），`required_execution` 是后续「保留文件
    语义」执行路径的接入依据，`adapter_available` 如实说桌面界面里当前有没有它（P01a 时恒为 false）。
    """
    extra = extra or {}
    ops = [str(o.get("op") or "") for o in extra.get("operations") or [] if isinstance(o, dict)]
    return {
        "operations": ", ".join(o for o in ops if o),
        "required_execution": str(extra.get("required_execution") or ""),
        "adapter_available": "true" if extra.get("adapter_available") is True else "false",
    }


#: worker 的通用失败码；带着 `extra.enoent` 时可能是 C++ 读取器找不到数据（ADR 0110 §一）。
SCRIPT_ERROR_CODE = "script_error"


#: 沙盒里落空的探路调用能引到「在脚本目录里运行」的错误码：脚本自己的失败、「没出图」、先判空再 exit（#1254）。
_WORKDIR_HINT_CODES = frozenset(
    {NO_FIGURES_CODE, NO_FIGURES_SILENT_CODE, SCRIPT_EXITED_CODE, SCRIPT_ERROR_CODE}
)


def _enoent_probe(enoent) -> dict | None:
    """C++ 读取器的「文件不存在」事实（`extra.enoent`）→ 一条运行时证据：它点名的路径若是相对的（或是 cwd 之内、
    换回相对的），就等于脚本在沙盒 cwd 下问了「这个路径存在吗」。绝对路径不依赖 cwd，不算。"""
    if not isinstance(enoent, dict):
        return None
    raw = enoent.get("filename") or enoent.get("named")
    if not isinstance(raw, str) or not raw:
        return None
    cwd = enoent.get("cwd") if isinstance(enoent.get("cwd"), str) else ""
    item = {"kind": "path", "target": inputremap._as_written(raw, cwd)}
    probe = figcapture.ProbeMisses()
    probe.note(**{"kind": item["kind"], "target": item["target"]})
    return probe.items[0] if probe.items else None


def workdir_hint_for(
    script_name: str, figures_dir, probe_misses, enoent=None, *, kinds=None
) -> dict | None:
    """worker 记下的沙盒里落空的相对探路调用（外加 C++ 读取器点名的那条相对路径，`enoent`）→ `workdir.probe_hint`；
    任何读不出来的情形都回 None（只是少一条引导）。码与 ADR 0110 的 `native_miss` 候选都不动。"""
    observed = list(probe_misses) if isinstance(probe_misses, list) else []
    extra = _enoent_probe(enoent)
    if extra is not None and extra not in observed:
        observed.append(extra)
    if not script_name or not figures_dir or not observed:
        return None
    try:
        return workdir.probe_hint(figures_dir, script_name, observed, kinds=kinds)
    except (OSError, ValueError) as exc:
        LOG.info("脚本目录引导拼不出来（%s）: %s", type(exc).__name__, script_name)
        return None


#: build **成功**时只有 glob 回空算「图可能缺数据」的证据：`exists("out")` / `isdir("cache")` 这类先判再建的
#: 常规写法在沙盒里为假、脚本目录里却有同名目录，成功的图不该因此被提示（错误上才放开全部种类）。
SUCCESS_HINT_KINDS = frozenset({figcapture.PROBE_GLOB})


def locked_writes_of_build(worker) -> list[str] | None:
    """上一次 build 里「写已有文件被系统拒绝（别的程序占着 / 只读）、改写进覆盖层」的项目相对路径；没有 → None。
    只给本机界面那枚胶囊（`/api/engine/render` / 试运行的 `locked_writes`）：不进回执、遥测、诊断与日志。"""
    locked = getattr(worker, "last_build_locked_writes", None)
    return list(locked) if isinstance(locked, list) and locked else None


def kept_aside_of_build(worker) -> list[dict] | None:
    """上一次 build 里与用户同时改了的文件：`[{file, saved_as}]`，项目相对路径（ADR 0255）；没有 → None。只给本机界面。"""
    return list(getattr(worker, "last_build_kept_aside", None) or []) or None


def failed_writes_of_build(worker) -> list[str] | None:
    """上一次 build 里没能存进项目的结果（盘满、建不出文件夹、换成了链接……），项目相对路径；没有 → None。只给本机界面。"""
    return list(getattr(worker, "last_build_failed_writes", None) or []) or None


def workdir_hint_of_build(worker, *, captured: bool = True) -> dict | None:
    """build 成功之后的引导：脚本在沙盒里 glob 回空却没报错（`ax.plot([])` 画出一条空线），脚本目录里同一个模式
    有文件 → 同形的 `workdir_hint`（`source = "runtime"`）。出图结果、状态码都不改（#1254）。

    `captured=False`（成功跑完却一张图都没捕获）：随后的 `missing_stem_error` 会放开全部探路种类，这里同一口径
    ——`if os.path.exists("data"): plot()` 在沙盒里跳过了画图，同样是数据在脚本目录里的证据（Codex #1846 P2）。"""
    return workdir_hint_for(
        getattr(worker, "script_name", ""),
        getattr(worker, "figures_dir", None),
        getattr(worker, "last_build_probe_misses", None),
        kinds=SUCCESS_HINT_KINDS if captured else None,
    )


def _offer_workdir_hint(err: "WorkerError", script_name: str, figures_dir) -> "WorkerError":
    """脚本在沙盒 cwd 下 `glob` / `listdir` / `exists` 落空、而同一个相对目标在脚本目录里找得到（运行时证据，ADR 0084）：
    给失败 / 没出图的错误挂上 `workdir_hint`（与首开同形的「在脚本目录里运行」引导）。码与消息一字不变。"""
    if err.code not in _WORKDIR_HINT_CODES or getattr(err, "missing_input", None) is not None:
        return err  # 已经有更具体的指认了（缺的文件），不叠第二个引导
    extra = err.extra or {}
    hint = workdir_hint_for(
        script_name, figures_dir, extra.get("probe_misses"), extra.get("enoent")
    )
    if hint is not None:
        err.workdir_hint = hint
    return err


def _offer_missing_input(err: "WorkerError", script_name: str, figures_dir) -> "WorkerError":
    """`_offer_missing_input_payload` + 运行时的脚本目录引导（`workdir_hint`）。三处调用方不变。"""
    return _offer_workdir_hint(
        _offer_missing_input_payload(err, script_name, figures_dir), script_name, figures_dir
    )


def _offer_missing_input_payload(
    err: "WorkerError", script_name: str, figures_dir
) -> "WorkerError":
    """数据找不到（ADR 0106）：给错误挂上弹窗载荷 `missing_input`。

    `missing_input`（worker 说得出缺的是哪一串）与「脚本跑完没出图」/「脚本自己 exit 了」
    （`no_figures_captured*` / `script_exited`，多半是先 `exists()` 判空再自己退出）两条路都挂：后者只剩脚本里写着、此刻哪儿都找不到的
    路径（`inputremap.static_missing`）。两样都没有就不挂——没什么可问的，错误块照旧。
    两条控制面与准备接口各调一处，载荷只在 `inputremap.payload_for` 里拼。
    """
    if err.code not in (
        MISSING_INPUT_CODE,
        NO_FIGURES_CODE,
        NO_FIGURES_SILENT_CODE,
        SCRIPT_EXITED_CODE,
        SCRIPT_ERROR_CODE,
    ):
        return err
    if not script_name or not figures_dir:
        return err
    via = inputremap.VIA_OPEN
    fact = (err.extra or {}).get("missing_input") if err.code == MISSING_INPUT_CODE else None
    try:
        if err.code == SCRIPT_ERROR_CODE:
            # C++ 读取器的「文件不存在」（ADR 0110 §一）：对得上脚本里的一串常量才弹，码不变
            fact = inputremap.native_miss(script_name, figures_dir, (err.extra or {}).get("enoent"))
            if fact is None:
                return err
            via = inputremap.VIA_NATIVE
        payload = inputremap.payload_for(script_name, figures_dir, fact, via=via)
    except (OSError, ValueError) as exc:  # 静态证据读不了：错误本身照报，只是不弹窗
        LOG.info("数据找不到的弹窗载荷拼不出来（%s）: %s", type(exc).__name__, script_name)
        payload = None
    if payload is not None:
        err.missing_input = payload
    return err


def missing_input_offer(script_name: str, figures_dir) -> dict | None:
    """「跑通了但没出图」时的静态载荷（ADR 0106）：试运行那条入口没有 WorkerError 可挂，直接要这一份。"""
    err = WorkerError("", code=NO_FIGURES_CODE)
    return _offer_missing_input(err, script_name, figures_dir).missing_input


def missing_stem_error(worker, stem: str, known) -> "WorkerError | None":
    """build 完了、请求的 `stem` 不在捕获表里：给出**渲染入口会给的那个错误**（同一个 code、同一段脚本输出）。

    渲染入口是 worker 报 `unknown_stem`（`known` = 捕获到的 stem 表）再经 `_explain_empty_capture` 换码；
    准备接口只拿到 build 响应、不发 stem 命令，要在这里按同一条路拼出来（QA 2026-09-24 PATH-B1：一张图都
    没捕获的面板，准备接口曾给 `ready`，只有渲染入口报 `no_figures_captured`）。`known` 不是列表（没告诉我）
    → None：与 `_explain_empty_capture` 同一条「只认显式」的纪律，不猜。"""
    if not isinstance(known, (list, tuple)):
        return None
    known = sorted(str(s) for s in known)
    if stem in known:
        return None
    script_name = getattr(worker, "script_name", "") or ""
    err = WorkerError(f"stem 不存在: {stem}", "", code="unknown_stem")
    # 沙盒里落空的探路调用也带上（#1254）：准备流程是默认的主流程，动态 glob 扫空 → 没捕获到图，
    # 不带的话 `_offer_workdir_hint` 看不到证据，用户只剩一句笼统的「没出图」
    misses = getattr(worker, "last_build_probe_misses", None)
    err.extra = {"known": known, **({"probe_misses": misses} if misses else {})}
    err.script_name = script_name
    try:
        tail = worker._log_tail()
    except Exception:  # noqa: BLE001 —— 读不到日志就按「一个字没打印」
        tail = ""
    return _offer_missing_input(
        _explain_empty_capture(err, script_name, known, tail or ""),
        script_name,
        getattr(worker, "figures_dir", None),
    )


#: worker 侧 `worker.SCRIPT_NEEDS_ARGUMENTS` 的镜像（Flask 进程不 import worker.py）。
SCRIPT_NEEDS_ARGUMENTS = "script_needs_arguments"


def _attach_script_output(err: "WorkerError", log_tail: str) -> "WorkerError":
    """`script_needs_arguments`：把 worker.log 尾巴接到 traceback 前面。

    argparse 的 `usage: … -c CLSTR -x METADATA` 是打到 stderr（= worker.log）的，
    异常对象里只有一个退出码 2——用户要知道「它要哪些参数」，答案只在日志里。
    两条控制面同一处拼，不各拼各的。
    """
    if err.code != SCRIPT_NEEDS_ARGUMENTS:
        return err
    tail = (log_tail or "").strip()
    if tail and tail not in err.traceback_text:
        err.traceback_text = f"{tail}\n\n{err.traceback_text}".strip()
    return err


def missing_module(text: str) -> str:
    """从 traceback 里认出「缺哪个包」，认不出回空串。

    内置 runtime 只带常用科学栈；用户脚本 import 了 rdkit/astropy 这类包时，
    甩一段 ModuleNotFoundError 的 traceback 等于什么都没说。认出包名才能给出
    「内置环境里没有 rdkit，去高级设置换成你自己的环境」这种可执行的提示。

    **本阶段刻意不自动 pip install**：往内置 runtime 里随便装东西会让它不再
    可复现，也让「重装就能修」这条退路失效。
    """
    m = _MISSING_RE.search(text or "")
    if not m:
        return ""
    name = m.group(1)
    if "." in name:
        # `No module named 'pkg.sub'` 说明 `pkg` **已经 import 到了**（顶层都找不到时 Python 报的是
        # `No module named 'pkg'`）：缺的是装着的包内部的一个子模块——包坏了（numpy 的
        # `numpy.core._multiarray_umath`）、版本太旧没有这个子模块、或本地同名文件遮住了它
        # （`'pkg' is not a package`）。都不是「缺依赖」，一键装顶层名装不回来（QA ENV-05-B1），
        # 交回原来的脚本错误与 traceback。
        return ""
    return name


@functools.lru_cache(maxsize=1)
def engine_module_names() -> frozenset[str]:
    """worker 装进私有包的引擎模块名——读 `worker.py` 里 `_ENGINE_MODULES` 字面量本身，不另抄一份。

    Flask 进程不 import worker.py（它要 matplotlib），所以按 AST 读那个元组；读不到回空集
    （= 退回旧判据，宁可漏判也不误判）。"""
    try:
        tree = ast.parse(WORKER_PY.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return frozenset()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "_ENGINE_MODULES" for t in node.targets
        ):
            try:
                names = ast.literal_eval(node.value)
            except ValueError:
                return frozenset()
            return frozenset(n for n in names if isinstance(n, str))
    return frozenset()


_FRAME_RE = re.compile(r'^\s*File "(?P<path>.*)", line \d+, in (?P<func>\S+)\s*$', re.M)


def missing_engine_module(text: str) -> str:
    """worker 在**装载引擎模块**时缺了自家文件 → 回缺的模块名；不是回空串。

    两个条件缺一不可：名字属于 `_ENGINE_MODULES`，并且 `ModuleNotFoundError` 之前的调用链里有一帧
    `File ".../bridgeboot.py", line N, in load_engine_modules`（文件名取 basename、两种路径分隔符都认；
    不是子串匹配——用户脚本自己定义一个 `load_engine_modules` 函数不算）。只看名字不够：
    `overrides` / `manifest` / `runtime` 在 PyPI 上都有同名包，用户脚本缺它们时仍是缺依赖。"""
    text = text or ""
    m = _MISSING_RE.search(text)
    if m is None:
        return ""
    name = missing_module(text)
    if name not in engine_module_names():
        return ""
    for frame in _FRAME_RE.finditer(text, 0, m.start()):
        if (
            re.split(r"[\\/]", frame.group("path"))[-1] == "bridgeboot.py"
            and frame.group("func") == "load_engine_modules"
        ):
            return name
    return ""


def structured_missing_module(value) -> str:
    """worker 随错误带来的结构化缺包名（`error.missing_module`）。敏感运行的自由文本诊断被整段删掉，
    `missing_module()` 的文本识别无从下手，靠它保住「缺依赖」分类；非法形状一律当没有。"""
    if isinstance(value, str) and _MODULE_NAME_RE.fullmatch(value):
        return value
    return ""


def structured_missing_dependency(fields) -> tuple[bool, str]:
    """worker 错误字段（`error` 对象 / `extra`）里的缺依赖事实 → `(是不是缺依赖, 模块名或空串)`。

    敏感运行里模块名只在能归因到脚本静态 import 时才带；没有名字时只剩分类标志，调用方仍按
    `missing_dependency` 处理（`module == ""`，界面走通用缺依赖提示）。形状不对一律当没有。"""
    if not isinstance(fields, dict):
        return False, ""
    module = structured_missing_module(fields.get("missing_module"))
    return bool(module) or fields.get("missing_dependency") is True, module


#: 缺依赖的去向（前端按这个字段选引导，不按文案判断）：
#: 可安装（能经可信解析映射到 PyPI distribution，一键安装）/ 装不了（映射不到，如 CERN ROOT，只能换一个装了它的
#: Python 环境）/ 标准库缺了（模块在解释器的 `sys.stdlib_module_names` 里，却 import 不到，典型是 Windows 内置
#: embeddable runtime 没有 tkinter）。平台专属标准库在另一种系统上缺失时，换 Python 也无法补齐。
INSTALL_ROUTE_INSTALLABLE = "installable"
INSTALL_ROUTE_UNRESOLVABLE = "unresolvable"
INSTALL_ROUTE_STDLIB = "stdlib_missing"
INSTALL_ROUTE_PLATFORM = "unsupported_platform"
INSTALL_ROUTES = (
    INSTALL_ROUTE_INSTALLABLE,
    INSTALL_ROUTE_UNRESOLVABLE,
    INSTALL_ROUTE_STDLIB,
    INSTALL_ROUTE_PLATFORM,
)

# 只对执行时已报缺失的模块分类，绝不拦静态 import（脚本可能有平台分支或本地同名模块）。
# worker 是本机子进程，平台与控制面相同；这是系统限制，不是宿主 Python 的打包缺口。
_PLATFORM_STDLIB = {
    "pwd": "posix",
    "grp": "posix",
    "fcntl": "posix",
    "termios": "posix",
    "winreg": "nt",
    "msvcrt": "nt",
    "_winapi": "nt",
}


def stdlib_install_route(module: str) -> str:
    """执行时缺失的标准库：先判平台限制，再判宿主的标准库名字表。其余交给可信解析。"""
    from . import importscan

    platform = _PLATFORM_STDLIB.get(module)
    if platform is not None and os.name in {"posix", "nt"} and platform != os.name:
        return INSTALL_ROUTE_PLATFORM
    return INSTALL_ROUTE_STDLIB if module in importscan.HOST_STDLIB else ""


def install_offer_blocked(route: str) -> bool:
    """这个去向下**不许出安装 offer**（pip 装不了标准库；项目 requirements 里即便写了 tkinter 也不算可信依赖）。
    三条入口——Flask worker 错误、准备会话、素材库探测——共用这一个判据，别各写各的。"""
    return route in {INSTALL_ROUTE_STDLIB, INSTALL_ROUTE_PLATFORM}


def missing_dependency_message(module: str, route: str = "") -> str:
    """缺依赖的主文案（后端原文，界面按 code 翻、回退用它）。**只有「可安装」才许说一键装上**：
    标准库缺了、映射不到 PyPI 的包（ROOT）装不上，说了就是骗人。"""
    if route == INSTALL_ROUTE_PLATFORM:
        return f"{module} 是其他系统专用的 Python 标准库，这个脚本无法在当前系统运行。"
    if route == INSTALL_ROUTE_STDLIB:
        return (
            f"{module} 是 Python 自带的标准库，但当前渲染环境里没有它（装不了）。"
            f"请在设置 → 诊断 → 技术详情里改用一个带有 {module} 的 Python / Conda 环境。"
        )
    if route == INSTALL_ROUTE_UNRESOLVABLE:
        return (
            f"Tavotto 装不了 {module}（找不到对应的安装包）。"
            f"请在设置 → 诊断 → 技术详情里改用一个装了 {module} 的 Python / Conda 环境。"
        )
    return (
        f"脚本用到的 {module} 在当前渲染环境里没有。"
        f"能装的话可以在这张图的提示里装上，也可以在设置 → 诊断 → 技术详情里改用你自己装了 {module} 的 "
        f"Python / Conda 环境。"
    )


def _engine_files_incomplete_error(mod: str, traceback_text: str) -> "WorkerError":
    # 文案只带 Tavotto 自家的模块名，不带路径（会话死亡的原文里有 worker.log 路径，这里不沿用）
    err = WorkerError(
        f"Tavotto 的程序文件不完整（缺少 {mod}），请重新安装。",
        traceback_text,
        code=ENGINE_FILES_INCOMPLETE_CODE,
    )
    err.engine_module = mod
    return err


def _tex_error(message: str, traceback_text: str, extra=None) -> "WorkerError | None":
    """TeX 工具链的失败 → 各自的稳定码（`texdiag`）；不是 TeX 的回 None。

    **先于缺依赖判**：LaTeX 日志是一大段外部文本，TeX 的失败也绝不是「pip 装个包」能修的——
    不能让它落进 `missing_dependency` 的一键安装出口。原始消息与 traceback 原样保留。
    敏感运行的 worker 丢掉了自由文本，只留结构化的 `tex`（`worker._sensitive_tex_fact`）：文本认不出时用它。"""
    fact = texdiag.classify(f"{message}\n{traceback_text}")
    if fact is not None:
        tex = fact.as_fact()
    else:
        given = extra.get("tex") if isinstance(extra, dict) else None
        if not (isinstance(given, dict) and given.get("kind") in texdiag.KINDS):
            return None
        tex = texdiag.clean_fact(given)
    err = WorkerError(message, traceback_text, code=texdiag.code_for(tex))
    err.extra = {"tex": tex}
    return err


#: 依赖安装**真正成功提交过**的 (项目, 解释器, 模块)：之后同一个解释器里这个模块仍然读不了，说明装包没有用，落到
#: `import_folder_unreadable`，不再循环出安装卡。只在安装成功时记（`deprepair` 的成功终态调 `note_unreadable_install`，
#: 带安装落地的那个环境的解释器），给错误分类从不记账。键里有解释器：项目切到另一个环境后，在旧环境里装过
#: 不挡新环境里本来可行的修复；项目切换环境（`reset_worker_python` / `deprepair.reset_state`）时清掉。进程内，不落盘。
_UNREADABLE_INSTALLED: set[tuple[str, str, str]] = set()
_UNREADABLE_INSTALLED_LOCK = threading.Lock()


def _unreadable_project_key(project) -> str:
    return projectenv._key(project) if project else ""


def _unreadable_env_key(python) -> str:
    """环境身份：解释器的规范化绝对路径（不 realpath：两个 venv 的解释器常同指向一个基础解释器）。"""
    return os.path.normcase(os.path.abspath(str(python))) if python else ""


def note_unreadable_install(project, module: str, python="") -> None:
    """一次依赖安装成功提交到 `project` 的 `python` 环境后调用：记下 `module` 在这个环境里装过了。"""
    if module:
        with _UNREADABLE_INSTALLED_LOCK:
            _UNREADABLE_INSTALLED.add(
                (_unreadable_project_key(project), _unreadable_env_key(python), module)
            )


def reset_unreadable_installs(project=None) -> None:
    """清掉记账：给了 `project` 只清它的，否则全清（项目切换环境 / 测试之间）。"""
    with _UNREADABLE_INSTALLED_LOCK:
        if project is None:
            _UNREADABLE_INSTALLED.clear()
        else:
            key = _unreadable_project_key(project)
            for item in [i for i in _UNREADABLE_INSTALLED if i[0] == key]:
                _UNREADABLE_INSTALLED.discard(item)


def _unreadable_install_done(project, python, module: str) -> bool:
    with _UNREADABLE_INSTALLED_LOCK:
        return (
            _unreadable_project_key(project),
            _unreadable_env_key(python),
            module,
        ) in _UNREADABLE_INSTALLED


def _short_text(value, limit: int) -> str | None:
    """事实里的短文本：非空、不超长、没有控制字符 / 反斜杠（路径里的 `/` 允许：项目相对的显示名）。"""
    if (
        not isinstance(value, str)
        or not value
        or len(value) > limit
        or any(ord(c) < 32 or c == "\\" for c in value)
    ):
        return None
    return value


def foreign_abi_error(
    message: str, traceback_text: str, extra=None, *, project=""
) -> "WorkerError | None":
    """worker / bridge 报来的结构化事实 `foreign_abi_folder` → 错误；没有或畸形回 None（ADR 0154）。

    脚本加进 `sys.path` 的私有目录里的编译扩展是为别的 Python 小版本编的，把环境里本来完好的同名包盖住了。
    换 Python 版本救不了、装包也救不了（环境里那份是好的）：失败卡只说这一句事实，主按钮是「跳过这个文件夹」。
    完整路径只在私有键 `foreign_abi_folder_private`，在这里换成服务端令牌（`pathignore.issue`）就地丢弃——
    路径不进 `err.extra`（诊断 / 投影 / 遥测读得到的那一份）。原始消息与 traceback 原样保留。"""
    given = extra.get("foreign_abi_folder") if isinstance(extra, dict) else None
    if not isinstance(given, dict):
        return None
    folder = _short_text(given.get("folder"), 120)
    abi = _short_text(given.get("abi"), 24)
    current = _short_text(given.get("current"), 12)
    if not (folder and abi and current):
        return None
    fact = {"folder": folder, "abi": abi, "current": current}
    module = given.get("module")
    if isinstance(module, str) and projectenv.valid_module_name(module):
        fact["module"] = module
    private = extra.get("foreign_abi_folder_private")
    if isinstance(private, dict):
        token = pathignore.issue(project, private.get("path"))
        if token:
            fact["ignore_token"] = token
    err = WorkerError(message, traceback_text, code=IMPORT_FOLDER_ABI_CODE)
    err.extra = {"foreign_abi_folder": fact}
    return err


def os_policy_block_error(message: str, traceback_text: str, extra=None) -> "WorkerError | None":
    """worker / bridge 报来的结构化事实 `os_policy_block` → 错误；没有或畸形回 None（TVD-4H2M）。

    Windows 的系统安全策略（智能应用控制 / WDAC / AppLocker）拒绝装载一个编译扩展：换 Python、装包（新装的同样没签名）、
    装 VC++ 运行库、改脚本都必败。错误号必须在 `bridgeboot.OS_POLICY_WINERRORS` 里且 `policy` 与它对得上；模块名过形状关，
    不合就不带（不因此丢掉整条事实）。原始消息与 traceback 原样保留。"""
    given = extra.get("os_policy_block") if isinstance(extra, dict) else None
    if not isinstance(given, dict):
        return None
    winerror = given.get("winerror")
    if isinstance(winerror, bool) or not isinstance(winerror, int):
        return None
    policy = bridgeboot.OS_POLICY_WINERRORS.get(winerror)
    if policy is None or given.get("policy") != policy:
        return None
    fact: dict = {"winerror": winerror, "policy": policy}
    module = given.get("module")
    if isinstance(module, str) and projectenv.valid_module_name(module):
        fact["module"] = module
    err = WorkerError(message, traceback_text, code=OS_POLICY_BLOCKED_CODE)
    err.extra = {"os_policy_block": fact}
    return err


def image_format_error(message: str, traceback_text: str, extra=None) -> "WorkerError | None":
    """worker / bridge 报来的结构化事实 `image_format_mismatch` → 错误；没有或畸形回 None（TVD-3MWS）。

    格式名必须在 `bridgeboot` 认得的闭集里且 claimed != actual，扩展名必须是认得的图片扩展名，显示名是短的项目相对路径
    （缺了就不带，敏感运行里就是这样）。原始消息与 traceback 原样保留。"""
    given = extra.get("image_format_mismatch") if isinstance(extra, dict) else None
    if not isinstance(given, dict):
        return None
    formats = set(bridgeboot.image_format_names())
    claimed, actual, ext = given.get("claimed"), given.get("actual"), given.get("ext")
    if claimed not in formats or actual not in formats or claimed == actual:
        return None
    if not isinstance(ext, str) or bridgeboot.image_format_of_extension(ext) != claimed:
        return None
    fact = {"claimed": claimed, "actual": actual, "ext": ext}
    file = given.get("file")
    if file is not None:
        file = _short_text(file, 120)
        if file is None:
            return None
        fact = {"file": file, **fact}
    err = WorkerError(message, traceback_text, code=IMAGE_FORMAT_MISMATCH_CODE)
    err.extra = {"image_format_mismatch": fact}
    return err


def unreadable_folder_error(
    message: str, traceback_text: str, extra=None, *, project="", python=""
) -> "WorkerError | None":
    """worker / bridge 报来的结构化事实 `unreadable_folder` → 错误；没有或畸形回 None（ADR 0153 B）。

    读不了的那个模块若能映射到 PyPI 包名（`depresolve` 现有的 curated 表 / 同名预填），对当前解释器它就等于「缺包」：
    产出**现有的缺依赖错误**（带模块名），用户点一下装进受管环境，下次运行时查找器跳过读不了的那一处、用新装的这份。
    只有映射不到、或同一 (模块, 文件夹) 已装过仍然失败，才落到一句话的 `import_folder_unreadable`。
    目录名必须是短的单段名字（不含分隔符 / 控制字符），否则不信这条事实。原始消息与 traceback 原样保留。"""
    given = extra.get("unreadable_folder") if isinstance(extra, dict) else None
    folder = given.get("folder") if isinstance(given, dict) else None
    if (
        not isinstance(folder, str)
        or not folder
        or len(folder) > 120
        or any(c in folder for c in "/\\\r\n\0")
    ):
        return None
    fact = {"folder": folder}
    # 一键修复权限（Windows）：完整路径只在私有键 `unreadable_folder_private`，在这里换成服务端令牌就地丢弃——
    # 路径不进 `err.extra`（诊断 / 投影 / 遥测读得到的那一份），前端只拿到不透明的 `repair_token`
    private = extra.get("unreadable_folder_private") if isinstance(extra, dict) else None
    if isinstance(private, dict):
        token = folderrepair.issue(project, private.get("path"), private.get("file") or "")
        if token:
            fact["repair_token"] = token
    module = structured_missing_module(given.get("module"))
    if module and "." not in module and _mappable_to_distribution(module):
        if not _unreadable_install_done(project, python, module):
            err = _missing_dependency_error(module, traceback_text)
            err.extra = {"unreadable_folder": {**fact, "module": module}}
            return err
    if module:
        # 这个模块在这个项目里是「读不了的本地模块」：之后的联合计划不再把它当表外依赖去问包名（`depplan.plan`）
        folderrepair.note_unreadable_module(project, module)
    err = WorkerError(message, traceback_text, code=IMPORT_FOLDER_UNREADABLE_CODE)
    err.extra = {"unreadable_folder": fact}
    return err


def _mappable_to_distribution(module: str) -> bool:
    """模块名能不能**可信地**映射到 PyPI 包名：只认 `depresolve` 的 curated 表（`CURATED` + `SAME_NAME`），不另建表。

    `suggest_distribution` 的同名预填**不算**：它只是确认界面的初始值，没有任何来源核实。读不了的文件就在那个文件夹里，
    表外的名字多半是用户自己的模块，去 PyPI 装一个同名猜测的包基本肯定是错的（装不到 → 核对包名 → 又回来，死循环）。"""
    from . import depresolve

    if depresolve.not_pip_installable(module) is not None:
        return False
    return bool(depresolve.curated_distribution(module))


def _missing_dependency_error(mod: str, traceback_text: str) -> "WorkerError":
    if mod:
        route = stdlib_install_route(mod)
        err = WorkerError(
            missing_dependency_message(mod, route),
            traceback_text,
            code="missing_dependency",
            module=mod,
        )
        err.install_route = route
        return err
    return WorkerError(
        "脚本用到的某个依赖包在当前渲染环境里没有（这次运行含敏感参数，不显示包名）。"
        "可以在设置 → 诊断 → 技术详情里改用装齐了依赖的 Python / Conda 环境。",
        traceback_text,
        code="missing_dependency",
    )


def is_frozen() -> bool:
    """是否跑在 PyInstaller 打出的独立应用里（.app / .exe）。"""
    return runtime.is_frozen()


def _bootstrap_venv_python() -> str | None:
    """`bootstrap.install()` 自建 venv 里的解释器路径（不保证存在）；算不出回 None。"""
    from . import bootstrap

    try:
        return str(bootstrap.venv_python())
    except (OSError, ValueError):
        return None


def _configured_source(path: str) -> str:
    """用户配置里的那条解释器是「他自己挑的」还是「Tavotto 自己建的」。

    两者都排在内置 runtime 前面（用户的显式选择优先），但报给界面和诊断包时
    要分得清：managed_venv 是我们该负责的，configured 是用户自己的环境。
    """
    managed = _bootstrap_venv_python()
    if not managed:
        return SOURCE_CONFIGURED
    return SOURCE_MANAGED if same_python(path, managed) else SOURCE_CONFIGURED


def _prioritized_candidates() -> list[tuple[str, str]]:
    """(解释器路径, 来源) 按优先级排列——**解释器选择顺序的唯一出处**。

    1. `TAVOTTO_WORKER_PYTHON`      —— 环境变量，最高优先级的应急/高级覆盖
    2. 用户在设置里指定的      —— 他明确挑过的环境，任何时候都压过我们的默认
    3. Tavotto 内置 runtime    —— Windows 桌面版随包附带（装完即用，不联网）
    4. 自身                    —— `pip install tavotto[worker]` 单环境安装
    5. 系统 Python / Conda     —— 兼容回退，桌面版的老行为

    **打包成独立应用时必须跳过 sys.executable**：那时它是 Tavotto 自己那个
    可执行文件，不是 Python 解释器；拿它去跑 `-c "import matplotlib"` 会以
    莫名其妙的参数把应用再启动一次。

    第 5 条留着不是摆设：用户的论文脚本可能要 import 内置 runtime 里没有的包
    （rdkit、astropy、自家实验室的库），那时他自己那套环境才是对的。
    """
    import sys

    cands: list[tuple[str | None, str]] = [
        (worker_python_env(), SOURCE_ENV),
    ]
    configured = config.worker_python()
    if configured:
        source = _configured_source(configured)
        # `bootstrap.install()` 写进 config 的自建 venv 不占这个「用户指定」的槽位
        # （Codex 评审 #469 P2）：它在下面自己那一档；这里也列的话去重会留住这个
        # 靠前的位置，「自身之后」就成了空话。
        if source != SOURCE_MANAGED:
            cands.append((configured, source))
    cands.append((runtime.bundled_python(), SOURCE_BUNDLED))
    if not is_frozen():
        cands.append((sys.executable, SOURCE_CURRENT))
        # Tavotto 在源码模式下自建的 venv（`bootstrap.install()`，桌面版有内置 runtime
        # 时 `can_install` 为假、根本不会建）**自己就是一档候选**，不靠 config 里那条
        # `worker.python`：那条被清掉（缺包卡片的「恢复自动检测」、设置里留空并应用）
        # 之后它仍然找得到，否则这台本来就没有别的科学栈的机器会退回
        # `no_worker_python`、再装一遍又写回同一条设置——一个圈（Codex 评审 #469 P1）。
        # 排在自身之后、系统链之前：它只在自身与系统链都没有科学栈时才会被建出来。
        # 与 config 那条同路径时靠 `select_worker_python` 的去重，标签不变。
        cands.append((_bootstrap_venv_python(), SOURCE_MANAGED))

    system = _system_python_paths()
    cands += [(p, SOURCE_SYSTEM) for p in system]
    return [(p, src) for p, src in cands if p]


def _system_python_paths(
    *,
    which: Callable[[str], str | None] | None = None,
    glob: Callable[[str], list[str]] | None = None,
    nt: bool | None = None,
) -> list[str | None]:
    """系统 Python / Conda 的常见落点（第 5 档）——**执行路径与只读扫描共用这一份清单**。

    `which` / `glob` 可注入：自动扫描（`system_python_candidates(budget=)`）换成跳过 UNC、遵守预算与取消的版本，
    清单本身不分叉，两边看到的是同一批身份。"""
    import os

    which = which or shutil.which
    glob = glob or _glob
    nt = os.name == "nt" if nt is None else nt
    # 一律用字符串拼路径：pathlib.Path 会按 os.name 分派 Posix/Windows 实现，
    # 在非目标平台上构造另一半会直接抛 UnsupportedOperation。
    home = os.path.expanduser("~")
    system: list[str | None] = []
    if nt:
        system += [which("python"), which("python3")]
        # python.org 与 conda 的常见落点。内置 runtime 缺失/损坏时全靠这里
        # 把用户已有的环境翻出来，值得多找几个地方。
        local = os.environ.get("LOCALAPPDATA")
        roots = ([local + r"\Programs\Python"] if local else []) + ["C:\\"]
        for root in roots:
            system += glob(root + r"\Python*\python.exe")
        system += [f"{home}\\{n}\\python.exe" for n in ("anaconda3", "miniconda3")]
    else:
        system += [
            "/opt/homebrew/opt/python@3.13/libexec/bin/python3",  # macOS Homebrew
            "/opt/homebrew/bin/python3",
            which("python3"),
            "/usr/bin/python3",
        ]
        # python.org 的 framework 安装（新版优先）与 conda
        system += glob("/Library/Frameworks/Python.framework/Versions/*/bin/python3")
        system += [f"{home}/{n}/bin/python3" for n in ("anaconda3", "miniconda3", "mambaforge")]
    return system


def _is_network_path(path: str) -> bool:
    """UNC / 网络共享路径（`\\\\host\\share`、`//host/share`）。碰它（`which` / `is_file` / `glob`）会联系共享、
    断线时卡住，Windows 上还会发 NTLM——自动扫描一律不碰（与 `scanbudget` 对项目内 UNC 的立场同一条）。"""
    return path.startswith(("\\\\", "//"))


def _scan_glob_nt(pattern: str, budget, walker) -> list[str]:
    """Windows 语义的只读扫描版 glob：**不**让 `glob` 去跟随通配段匹配到的目录（`C:\\Python312` 本身可能是指向
    断线共享的 junction，glob 为了找 `python.exe` 会穿过它）。字面父目录逐级过 `walker`；父目录用
    `os.scandir` 枚举，通配段按 fnmatch 比名字，命中的目录先过 `walker`（`lstat` 不跟随，重定向 / UNC 拒）
    再拼尾部。只支持「字面前缀 + 一个通配目录段 + 字面尾部」（`_system_python_paths` 的形状）；别的形状回空。"""
    import fnmatch

    drive, rest = ntpath.splitdrive(pattern)
    lead = rest[:1] if rest[:1] in ("\\", "/") else ""
    segs = [x for x in re.split(r"[\\/]+", rest) if x]
    wild = [i for i, x in enumerate(segs) if re.search(r"[*?\[]", x)]
    if len(wild) != 1 or wild[0] == len(segs) - 1 or not (drive + lead or wild[0]):
        return []
    i = wild[0]
    parent = os.path.join(drive + lead, *segs[:i])
    tail = segs[i + 1 :]
    if walker.redirected(parent) is not None:
        return []
    out: list[str] = []
    want = os.path.normcase(segs[i])
    # 边枚举边记账：每个条目（不论是否命中）都先扣预算、超预算或取消即停——大盘根（`C:\`）不能先整目录读完
    # 再记账（Codex #957）。只缓冲命中的名字，排序也只排它们。
    names: list[str] = []
    try:
        with os.scandir(parent) as it:
            for e in it:
                if not budget.charge_entry():
                    break
                if fnmatch.fnmatchcase(os.path.normcase(e.name), want):
                    names.append(e.name)
    except (OSError, ValueError):
        return []
    for name in sorted(names, reverse=True):
        child = os.path.join(parent, name)
        if walker.redirected(child) is not None:
            continue
        out.append(os.path.join(child, *tail))
    return out


def _scan_which(budget, nt: bool, walker) -> Callable[[str], str | None]:
    """只读扫描版 `shutil.which`：逐项 PATH 过预算，跳过 UNC / 空项，取消或超预算就停。
    Windows 语义下 PATH 目录的**每一级祖先**与候选本身若是重定向条目也跳过（`walker` 逐级不跟随 lstat，
    不 `isfile`；目录的结果按路径缓存，同一目录下的多个扩展名不重复）。"""
    import os

    def which(name: str) -> str | None:
        exts = [""]
        if nt:
            exts = [e for e in os.environ.get("PATHEXT", ".EXE").split(os.pathsep) if e] or [".EXE"]
        for d in os.environ.get("PATH", "").split(os.pathsep):
            if not d or _is_network_path(d):
                continue
            if walker.redirected(d) is not None:
                continue
            for ext in exts:
                if not budget.charge_entry():
                    return None
                cand = os.path.join(d, name + ext)
                if walker.redirected(cand) is not None:
                    continue
                if os.path.isfile(cand) and (nt or os.access(cand, os.X_OK)):
                    return cand
        return None

    return which


def system_python_candidates(*, budget=None, nt: bool | None = None) -> list[tuple[str, str]]:
    """这台机器上已有的解释器——老链条第四、五级（自身 / 系统 Python / Conda）。

    给项目环境接手的第二层用（ADR 0044）：内置 runtime 缺包、项目里又没有
    venv 时，把这些逐个体检一遍。**不新加任何发现逻辑**：候选就是
    `_prioritized_candidates()` 已经枚举的那些位置，只是丢掉前三级——环境变量
    与设置里指定的那个若存在就是当前渲染环境（正是报缺包的那个），内置
    runtime 永远不缺 matplotlib 却正因缺别的包才走到这里。

    `budget`（`scanbudget.Budget`，导入即扫描传）：只读扫描版——同一份清单，但 PATH 逐项过预算、UNC / 网络路径
    一律不碰（不 `which`、不 `is_file`、不 `glob`），到期 / 取消停在已枚举的部分（账本记 time_budget /
    cancelled → 报告 partial）。不传 = 执行路径的老行为。
    """
    import os
    import stat
    import sys

    if budget is None:
        pairs = _prioritized_candidates()
        wanted = [(c, s) for c, s in pairs if s in (SOURCE_CURRENT, SOURCE_SYSTEM)]
        guard = None
    else:
        nt = os.name == "nt" if nt is None else nt

        walker = scanbudget.PathWalker(nt=nt, budget=budget)

        def scan_glob(pattern: str) -> list[str]:
            if _is_network_path(pattern) or not budget.charge_entry():
                return []
            if not nt:
                return _glob(pattern)  # POSIX 语义下链接是常态（walker 空操作），保持原 glob
            return _scan_glob_nt(pattern, budget, walker)

        paths = _system_python_paths(which=_scan_which(budget, nt, walker), glob=scan_glob, nt=nt)
        wanted = [] if is_frozen() else [(sys.executable, SOURCE_CURRENT)]
        wanted += [(p, SOURCE_SYSTEM) for p in paths if p]
        guard = budget
    out: list[tuple[str, str]] = []
    for cand, source in wanted:
        if guard is not None and (_is_network_path(cand) or not guard.charge_entry()):
            continue
        try:
            if guard is not None and nt:
                # 构造出的「本地样子」候选可能在任何一级（祖先或叶子）是指向断线共享的 symlink / junction：
                # 从盘符根起逐级不跟随地查（祖先之下零 lstat），再用叶子的 lstat 判常规文件，不调用跟随型谓词。
                if walker.redirected(cand) is not None:
                    continue
                if not stat.S_ISREG(os.lstat(cand).st_mode):
                    continue
            elif not Path(cand).is_file():
                continue
        except (OSError, ValueError):
            continue
        out.append((cand, source))
    if guard is not None:
        guard.stop_reason()  # 到期 / 取消要进账本（不足 64 项时 charge_entry 不查时钟）
    return out


def _candidate_pythons() -> list[str | None]:
    """按优先级列出可能装了 matplotlib 的解释器（跨平台）。

    只是 `_prioritized_candidates()` 丢掉来源标签的视图，保留给不关心来源的
    调用方（bootstrap 的基础解释器探测、updater 的安装方式判断）。
    """
    return [p for p, _ in _prioritized_candidates()]


def _glob(pattern: str) -> list[str]:
    """新版优先的安全 glob：目录不存在/没权限时回空表，不把启动流程带崩。"""
    import glob as _g

    try:
        return sorted(_g.glob(pattern), reverse=True)
    except OSError:
        return []


def worker_env(python: str, source: str, *, base: dict | None = None) -> dict | None:
    """worker 子进程的环境变量——三条 spawn 路径（Python 池 / workerd 规格 / workerd 会话的
    spec）的**唯一出处**：内置 runtime → `runtime.child_env()`；Tavotto 自己数据目录里的环境
    （受管环境、worker-env）→ `runtime.owned_env()`（缓存落回数据目录）；用户的环境 → None
    （原样继承）。`base={}` 回增量（workerd 只收增量）。"""
    if source == SOURCE_BUNDLED:
        return runtime.child_env(base=base)
    # 不会被激活的 Conda 形状 prefix 另补 DLL 搜索 PATH（workerd 规格只收增量：`base` 给了就按增量补）
    return launcher_mod.with_prefix_dll_path(
        python, runtime.owned_env(python, base), delta=base is not None
    )


#: 选解释器预检（`_has_matplotlib`）的总预算：Conda 激活捕获 + import 探针共用
_HAS_MPL_BUDGET_S = 30.0


# 同一次状态查询恰好要选解释器时，从那次真实 import 顺带取版本。
# 只交给发起探针的调用者，不进入解释器缓存，也不跨并行请求传播。
_STATUS_VERSIONS: contextvars.ContextVar[dict[tuple[str, bool], str] | None] = (
    contextvars.ContextVar("status_versions", default=None)
)


@contextlib.contextmanager
def collect_status_versions():
    versions: dict[tuple[str, bool], str] = {}
    token = _STATUS_VERSIONS.set(versions)
    try:
        yield versions
    finally:
        _STATUS_VERSIONS.reset(token)


@_timed_probe("probe_matplotlib_ms")
def _has_matplotlib(python: str, *, bundled: bool = False) -> bool:
    """真去 import 一次。manifest 说装了不算数——DLL 缺失、被杀毒软件隔离了
    某个 .pyd，都是「文件在但 import 不了」。

    **探测与真正起 worker 必须用同一套 env/args**（`bundled` 时的
    `child_env()` / `child_args()`）。Windows 上 `._pth` 的隔离模式顺手挡住了
    敌意环境变量，**macOS 上没有任何东西挡**：用户从终端启动 Tavotto 时，
    shell 里为 Conda 或自家项目设的 `PYTHONHOME` / `PYTHONPATH` 会原样传给
    内置解释器，这一句 `import matplotlib` 当场失败——于是一个完全好用的
    内置 runtime 被判成「不可用」，退回别的 Python 甚至报「没有渲染环境」，
    而同一个解释器在 worker 那条路上是好的。只在「从终端启动」时复现，
    从 Finder 双击一切正常。

    非内置解释器多一个 `-B`（`runtime.probe_args`）：只读探测不往用户解释器的安装目录写
    `.pyc`；它不改 import 的结果，「同一套」要对齐的那几个维度不变。
    """
    args = runtime.probe_args(bundled=bundled)
    # 需要 Conda 激活的解释器：预检也用激活后的环境（与 worker 同一个启动决策）
    # 激活取环境失败 → `LauncherUnavailable` 原样抛出（不是“没有 matplotlib”，不进体检缓存）。
    # 激活与探针共用一个 30s 预算；激活把它用完同样是瞬时的不可用，不是“没有 matplotlib”
    deadline = time.monotonic() + _HAS_MPL_BUDGET_S
    base_env = runtime.probe_env(python, bundled=bundled)
    env = launcher_mod.activate_env(python, base_env, timeout=_HAS_MPL_BUDGET_S)
    # 状态页的版本探针使用原始 probe_env，激活另一个环境后不能代答。
    versions = _STATUS_VERSIONS.get() if env == base_env else None
    expr = "import matplotlib"
    prefix = "mpl-version="
    if versions is not None:
        # 只有 import 失败才判环境不可用。取不到版本仍由原版本探针处理。
        # 用标记区分版本与 sitecustomize、用户包等自己打到 stdout 的文字。
        expr += (
            "\ntry:\n"
            f" print({prefix!r} + str(matplotlib.__version__))\n"
            "except (Exception, SystemExit):\n pass"
        )
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise launcher_mod.LauncherUnavailable(
            "经 Conda 激活取环境用完了预检的时间预算；请稍后再试"
        )
    try:
        # stdin 必须显式断开：桌面 sidecar 的 stdin 是「父进程死亡信号」管道，
        # 绝不能被子进程继承（Windows 上实测继承它会让子解释器启动挂死 30s，
        # 症状是桌面版「渲染环境不可用」而同一解释器在终端里探测秒过）
        probe = subprocess.run(
            [python, *args, "-c", expr],
            capture_output=True,
            timeout=remaining,
            stdin=subprocess.DEVNULL,
            env=env,
            creationflags=runtime.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        launcher_mod.raise_if_unlocated(python)  # 找不到 conda 的 Conda 环境：失败不是结论
        return False
    if probe.returncode != 0:
        launcher_mod.raise_if_unlocated(python)
    elif versions is not None and probe.stdout:
        output = probe.stdout.decode("utf-8", errors="replace").strip()
        if output.startswith(prefix) and len(output.splitlines()) == 1:
            versions[python, bundled] = output.removeprefix(prefix)
    return probe.returncode == 0


def _no_python_error() -> "WorkerError":
    """一个可用解释器都没有时，报哪种错。

    Windows 桌面版**本该**自带 runtime，所以那里的失败不是「你没装 Python」，
    而是「安装文件不完整」——两者要给用户的动作完全不同（重装 vs 去装 Python），
    code 也必须分开，否则前端只能给一句谁也用不上的通用提示。
    """
    st = runtime.status()
    if st["code"]:
        return WorkerError(runtime.repair_hint(), code=st["code"])
    # 前端认这个 code，据此弹「自动安装渲染环境」而不是把这段话直接甩给用户
    return WorkerError(
        "找不到装有 matplotlib 的 Python。可在设置里让 Tavotto 自动装一个，"
        "或指定你已有的解释器（环境变量 TAVOTTO_WORKER_PYTHON 同样有效）。",
        code="no_worker_python",
    )


#: 显式选择失效时的稳定 code（U03，FO15 / FO16 / FO-013）：用户在设置里指定的、或环境
#: 变量点名的解释器**存在但用不了**（import 不到 matplotlib / 起不来），或设置里指定的那条
#: 已经不在了。**不静默换一个能 import 的**——那正是「显式选择被自动推断覆盖」。
#: 异常上挂 `explicit = {source, python, reason}`，界面据此说清是哪一条、为什么。
EXPLICIT_UNUSABLE_CODE = "explicit_python_unusable"
#: 两种「显式」来源：设置里指定的，与环境变量点名的。`managed_venv` 虽也存在同一个设置键
#: 里，但它是 Tavotto 自建的，不是用户的选择——它坏了走老链条继续找是对的。
_EXPLICIT_SOURCES = frozenset({SOURCE_ENV, SOURCE_CONFIGURED})


def _explicit_unusable(source: str, python: str, reason: str) -> "WorkerError":
    label = SOURCE_LABELS.get(source, source)
    why = {
        "missing": "这条路径已经不存在",
        "no_matplotlib": "它 import 不到 matplotlib（或起不来）",
    }.get(reason, reason)
    err = WorkerError(
        f"{label} 指定的解释器用不了：{why}（{python}）。"
        "Tavotto 不会自动换成别的环境：请重新指定，或清除这条设置回到自动选择。",
        code=EXPLICIT_UNUSABLE_CODE,
    )
    err.explicit = {"source": source, "python": python, "reason": reason}
    return err


def select_worker_python() -> tuple[str, str]:
    """挑一个装了 matplotlib 的解释器，回 (路径, 来源)。

    来源是给人看的（环境状态 API / 诊断包 / 冒烟断言）：同样一条路径，
    「内置」和「你自己的 conda」在排障时的含义天差地别。

    **显式来源不许被跳过**（U03，ADR 0057）：设置里指定的 / 环境变量点名的解释器存在
    但 import 不到 matplotlib 时，以前这里静默滑到下一条候选——用户以为在用 A，图是 B
    画的，而界面一个字都不说。现在抛 `explicit_python_unusable`（带原因），由用户决定。
    唯一保留的宽容：**环境变量**指向一条已不存在的路径按「没设」处理——它写在 shell rc /
    别的工具的配置里，往往是过期的全局状态，`test_a_stale_env_var_does_not_hide_an_explicit_setting`
    钉着；设置里指定的那条不在了则要说出来（那是用户在这个应用里做的选择）。
    """
    global _worker_choice
    # 只读选择可以在设置变化后重试一次。持续变化就由原有的 environment_changed
    # 交还调用方，不在后台无限重试，也不把旧的成功或失败交给新一代。
    for _ in range(2):
        with _python_state_lock:
            epoch, cached = _python_epoch, _worker_choice
        try:
            target, source = _select_worker_python(epoch, cached)
        except WorkerError as exc:
            with _python_state_lock:
                if epoch == _python_epoch and exc.code != ENVIRONMENT_CHANGED:
                    raise
        else:
            with _python_state_lock:
                if epoch == _python_epoch:
                    _worker_choice = target, source
                    return target.python, source
        versions = _STATUS_VERSIONS.get()
        if versions is not None:
            versions.clear()
    raise _environment_changed()


def _select_worker_python(
    epoch: int, cached: tuple[_ProbeTarget, str] | None
) -> tuple[_ProbeTarget, str]:
    global _worker_choice
    if cached is not None:
        target, source = cached
        try:
            still_there = Path(target.python).exists()
        except OSError:
            still_there = False
        if still_there and target == _ProbeTarget.read(target.python):
            return cached
        if not still_there:
            LOG.warning("已选定的渲染解释器不在了，重新选择: %s", target.python)
        with _python_state_lock:
            if _worker_choice is cached:
                _worker_choice = None
    seen: set[str] = set()
    launcher_failure: WorkerError | None = None
    for cand, source in _prioritized_candidates():
        try:
            exists = Path(cand).exists()
        except OSError:
            exists = False
        if not exists:
            # 「不存在」按来源各自判，**在去重之前**：环境变量与设置里指着同一条已不存在的
            # 路径时，先去重会让设置那条被跳过、然后静默滑到系统解释器（Codex #454 P2）。
            if source == SOURCE_CONFIGURED:
                raise _explicit_unusable(source, cand, "missing")
            continue
        if cand in seen:
            continue
        seen.add(cand)  # 同一个解释器不重复探测（每次探测最多 30s）
        # 枚举候选时另一路可能已经完成体检，离开了单飞表。只认走到当前
        # 候选才命中的同路径、同来源、同启动上下文，不能借缓存跳过前面的显式选择。
        target = _ProbeTarget.read(cand)
        with _python_state_lock:
            if epoch != _python_epoch:
                raise _environment_changed()
            if _worker_choice == (target, source):
                return target, source
        try:
            has_mpl = _has_matplotlib_once(cand, bundled=source == SOURCE_BUNDLED, target=target)
            if target != _ProbeTarget.read(cand):
                raise _environment_changed()
        except launcher_mod.CaptureDeferred:
            raise  # 持锁时缓存没命中：不是“这个候选不行”，不许跳到下一个候选（那会静默换解释器）
        except launcher_mod.LauncherUnavailable as exc:
            # 激活取环境失败：既不是“可用”也不是“缺 matplotlib”，不缓存。显式选择的把稳定码交给用户；
            # 默认链条 / 系统候选只跳过这一个，继续试后面的
            err = _launcher_error(exc)
            if source in _EXPLICIT_SOURCES:
                raise err from exc
            launcher_failure = launcher_failure or err
            continue
        if has_mpl:
            LOG.info("渲染解释器: %s（来源 %s）", cand, logsafe.known(source, SOURCE_LABELS))
            return target, source
        if source in _EXPLICIT_SOURCES:
            raise _explicit_unusable(source, cand, "no_matplotlib")
    if launcher_failure is not None:
        raise launcher_failure  # 没有别的可用候选：说真话（Conda 激活失败），不说“找不到装有 matplotlib 的 Python”
    raise _no_python_error()


def find_worker_python() -> str:
    """找一个装了 matplotlib 的解释器（Flask 自己的 .venv 可能没有）。"""
    return select_worker_python()[0]


#: 项目记住的解释器**这次进程里**验过没有（避免每次 get() 都起一个 Python）：
class _ProbeFlight:
    """一次正在进行的 `import matplotlib` 探测；同一键上的后来者等它，而不是各起一个子进程。"""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.result: bool | None = None  # None = 领头者失败，没有可共享的结论


#: 同一路径在重建、启动上下文变化或设置重置后不能再等旧探测。
_probe_flights: dict[tuple[_ProbeTarget, bool], _ProbeFlight] = {}
#: 后来者最多陪领头者等这么久（领头者自己的预算是 `_HAS_MPL_BUDGET_S`），超了就自己探测，不无限等
_PROBE_FOLLOW_TIMEOUT_S = _HAS_MPL_BUDGET_S + 5.0


def _has_matplotlib_once(
    python: str, *, bundled: bool = False, target: _ProbeTarget | None = None
) -> bool:
    """`_has_matplotlib` 的单飞版：同一条解释器**同时**的多个探测合并成一个子进程。

    冷启动时渲染、准备会话、预热会同时解析解释器，每一路都先 `python -c "import matplotlib"`
    （体检结论要等第一个探测落地才进缓存）。慢盘 / 商店版 Python 上一次探测十几秒，N 路并发 =
    N 倍 CPU 与磁盘争用，前台那一路被后台拖慢（TVD-ZWV6）。只共享**成功得出的结论**：领头者抛异常
    （Conda 激活失败、`CaptureDeferred` 取决于调用线程的锁状态）时后来者各自重来，不继承别人的异常。
    """
    target = target or _ProbeTarget.read(python)
    key = (target, bundled)

    def probe(py: str) -> bool:
        # 调用形状与原来一致：只有内置 runtime 才带 `bundled`
        return _has_matplotlib(py, bundled=True) if bundled else _has_matplotlib(py)

    with _python_state_lock:
        if target.epoch != _python_epoch:
            raise _environment_changed()
        flight = _probe_flights.get(key)
        leader = flight is None
        if leader:
            flight = _probe_flights[key] = _ProbeFlight()
    if not leader:
        if flight.done.wait(_PROBE_FOLLOW_TIMEOUT_S) and flight.result is not None:
            return flight.result
        if target != _ProbeTarget.read(python):
            raise _environment_changed()
        return probe(python)
    try:
        flight.result = probe(python)
        return flight.result
    finally:
        with _python_state_lock:
            _probe_flights.pop(key, None)
        flight.done.set()


def alive_count() -> int:
    """池里此刻活着的会话数（只读）。后台预热据此给前台留位置（`prewarm.py`）。"""
    with _lock:
        return sum(1 for w in _workers.values() if w.alive())


#: 路径 → (结论, 验的那一刻的 `projectenv.interpreter_fingerprint`)。指纹对不上 = 同一路径上
#: 已经不是那个环境了（venv 被删了重建），结论作废重验（QA ENV-04-B1）。
#: **刻意不共用 `_lock`**：worker 构造函数在 `get()` 已持有 `_lock` 时调用
#: `resolve_worker_python()`，同一把非重入锁会当场自锁。
_project_python_ok: dict[tuple[str, str], tuple[bool, tuple]] = {}


def _cached_verdict(python: str, *, target: _ProbeTarget | None = None) -> bool | None:
    """这条解释器在本进程里的体检结论。路径重建、启动上下文变化或重置后重新体检。"""
    checked = target or _ProbeTarget.read(python)
    with _python_state_lock:
        if checked.epoch != _python_epoch:
            return None
        hit = _project_python_ok.get((python, checked.context))
    if hit is None or hit[1] != checked.fingerprint:
        return None
    return hit[0]


def _record_verdict(python: str, ok: bool, *, target: _ProbeTarget | None = None) -> None:
    checked = target or _ProbeTarget.read(python)
    with _python_state_lock:
        if checked.epoch != _python_epoch:
            if target is not None:
                raise _environment_changed()
            return
        _project_python_ok[(python, checked.context)] = (ok, checked.fingerprint)


def forget_python_verdict(python: str | None) -> None:
    """丢掉这条解释器的进程内体检结论：起在它上面的会话死了（`session_dead`）。

    指纹看不见「原环境里 `pip uninstall` 掉了 matplotlib」这类就地改动；会话一死就不再替它担保，
    下一次起会话前重新体检——自动记住的那条于是按 ADR 0057 作废、重新发现，而不是反复起在坏环境上。
    """
    if not python:
        return
    with _python_state_lock:
        for key in [
            k for k in _project_python_ok if k[0] == python
        ]:  # 所有启动上下文下的结论一起丢
            _project_python_ok.pop(key, None)


#: Tavotto 自己的引擎文件缺了（安装副本不完整，issue #961）：与 `missing_dependency` 分开——缺的不是用户的包，
#: 一键装包、换环境都救不了，该提示重装 / 修复安装。
ENGINE_FILES_INCOMPLETE_CODE = "engine_files_incomplete"
#: 脚本加进 `sys.path` 的项目外文件夹当前账户读不了，而 import 查找器跳过之后仍然失败（ADR 0153）。
#: 换环境 / 重装依赖都无效：失败卡只说这一句事实，AI 修复也带同一条事实。
IMPORT_FOLDER_UNREADABLE_CODE = "import_folder_unreadable"
#: 脚本加进 `sys.path` 的私有目录里的编译扩展是为别的 Python 小版本编的、盖住了环境里完好的同名包（ADR 0154）。
#: 换 Python 版本 / 装包都无效：让那个目录对这个项目不生效（`pathignore`），脚本与目录都不动。
IMPORT_FOLDER_ABI_CODE = "import_folder_abi_mismatch"
#: 脚本读的图片文件内容与扩展名不符（JPEG 存成了 `.png`，TVD-3MWS）：解码器按扩展名选、不嗅探内容，直接用 Python 跑同样失败。
#: 不是运行方式 / 环境的问题，也不改脚本和图片：失败卡只说这条事实，用户换成真正的文件。
IMAGE_FORMAT_MISMATCH_CODE = "image_format_mismatch"
#: Windows 的系统安全策略（智能应用控制 / WDAC / AppLocker）拒绝装载脚本要用的编译扩展（TVD-4H2M，`bridgeboot.os_policy_block_facts`）。
#: 换 Python / 装包 / 装系统组件 / 改脚本都必败：失败卡只如实说这一句，不再引向必败的修法。
OS_POLICY_BLOCKED_CODE = "module_blocked_by_os_policy"

#: 显式为**这个项目**挑的解释器失效时的稳定 code（U03，FO15 / FO16）。与
#: `EXPLICIT_UNUSABLE_CODE` 分开：那条是全局设置 / 环境变量，这条是项目级（用户在依赖修复
#: 面板采用的系统解释器、或为这个项目手填的那条）；界面要指到不同的设置项。
PROJECT_PYTHON_UNUSABLE_CODE = "project_python_unusable"
#: 脚本想写的文件夹没有写入权限（只读项目 / 只读卷），因此某些输出文件没生成。worker 侧
#: `worker.OUTPUT_FOLDER_READ_ONLY` 的镜像；出口是「另存一份到自己的文件夹」，换环境 / 改脚本都没用。
OUTPUT_FOLDER_READ_ONLY_CODE = "output_folder_read_only"
#: 这个解释器在 Tavotto 自己的会话缓存里建不了目录（用户代码之前就失败，TVD-B6MR）。worker 侧
#: `worker.INTERPRETER_CACHE_DENIED` 的镜像；出口是换回 Tavotto 自带的 Python，改脚本 / 让 AI 修都没用。
INTERPRETER_CACHE_DENIED_CODE = "interpreter_cache_denied"
#: 给 `tests/test_error_codes.py` 门禁读的注册表（它按字面量扫源码，常量式的 code 看不见）。
ERROR_CODES = (
    SCRIPT_ENTRY_MISSING_CODE,
    SCRIPT_SOURCE_MISSING_CODE,
    OUTPUT_FOLDER_READ_ONLY_CODE,
    INTERPRETER_CACHE_DENIED_CODE,
    EXPLICIT_UNUSABLE_CODE,
    PROJECT_PYTHON_UNUSABLE_CODE,
    ENGINE_FILES_INCOMPLETE_CODE,
    IMPORT_FOLDER_UNREADABLE_CODE,
    IMPORT_FOLDER_ABI_CODE,
    IMAGE_FORMAT_MISMATCH_CODE,
    OS_POLICY_BLOCKED_CODE,
    WRITE_OUTSIDE_ROOTS_CODE,
    # worker 直出位图超像素预算（`figcapture.check_export_raster`）：写回事务的 PNG 目标走到这里
    figcapture.EXPORT_RASTER_TOO_LARGE_CODE,
)

#: 自动记住的项目解释器被判失效并作废的记录：项目键 → {python, reason, trigger}。给准备
#: 计划读（`invalidated_decision`），让「为什么这次重新发现了」有据可查；`reset_worker_python()`
#: 清掉。
_invalidated: dict[str, dict] = {}


def invalidated_decision(figures_dir: str | Path) -> dict | None:
    """这个项目上一条自动记住的解释器是不是刚被作废了（只读；没有回 None）。"""
    key = projectenv._key(figures_dir)
    with _python_state_lock:
        return _invalidated.get(key)


def consume_invalidated(figures_dir: str | Path) -> dict | None:
    """取走（并清掉）这个项目上一条「刚被作废」的事实——**只报告一次**（Codex #820 r4221391657）。

    `_invalidated` 只在 `reset_worker_python()` 时清，不消费的话之后每一次检查都会再报一遍「换过了」。
    准备计划把它写进报告的那一刻就算这次转变已经说出口；下一次检查看不到它，除非又发生了新的作废。"""
    key = projectenv._key(figures_dir)
    with _python_state_lock:
        return _invalidated.pop(key, None)


def first_open_outcome(figures_dir: str | Path) -> dict | None:
    """这个项目首开发现的结果（只读缓存；没做过回 None）——准备计划写 `environment.discovery`。"""
    return projectenv.cached_first_open(figures_dir)


def resolve_worker_python(
    figures_dir: str | Path | None = None, *, script: str | None = None, discover: bool = True
) -> tuple[str, str]:
    """**某个项目**该用哪个解释器，回 (路径, 来源)——项目级决策的唯一出处。

    优先级（「用户显式选择 > 自动猜测」，ADR 0018 §优先级；U03 / ADR 0057 加第 4 条）：

    1. `TAVOTTO_WORKER_PYTHON`   —— 环境变量
    2. 用户在设置里指定的         —— 全局显式选择
    3. **这个项目记住的解释器**   —— 自动定下来的，或用户为该项目挑的
    4. **项目自己带的 venv**      —— 首次科学执行之前发现 + 体检，健康就采用并记住（FO11）
    5. 内置 runtime / 自身 / 系统 —— `select_worker_python()` 的老链条

    第 3 条排在内置**之前**而不是之后：一旦某个项目已经确认「内置环境缺包跑
    不了它、项目 `.venv` 可以」，每次都先从内置重来一遍只是把同一个
    `missing_dependency` 重演一次，用户看到的是「每次打开都先失败一下」。
    1、2 仍然压过它——用户显式挑过的环境任何时候都不该被自动决策盖掉。

    第 4 条是 U03 把「发现 / 体检 / 记住」前移到首次执行之前：以前项目 venv 只在内置
    环境报缺包**之后**才被找出来，「先用内置跑错一次」是常态（FO11 明令禁止）。发现与
    体检只做一次（`projectenv.first_open_candidate` 按项目缓存），采用即记住
    （`automatic=True, trigger=first_open`），下次打开走第 3 条。`discover=False` 是给
    只想知道「此刻的决策」而不该起子进程的读者（环境状态 API）用的。

    **失效的显式选择不静默替换**（FO15 / FO16 / FO-013）：第 1、2 条由
    `select_worker_python()` 抛 `explicit_python_unusable`；第 3 条里用户为项目挑的
    （`automatic=False`）不在了 / 用不了抛 `project_python_unusable`；只有**自动**记住的
    才作废并重新发现——那本来就是机器的决定，作废的事实记在 `invalidated_decision()`。

    不给 `figures_dir`（无项目上下文的诊断、bootstrap）时退化成
    `select_worker_python()`，行为一字不变。
    """
    if figures_dir is None:
        return select_worker_python()
    scoped = _scoped_pin(figures_dir)
    if scoped is not None:
        if not scoped.matches(scoped.python):
            raise _environment_changed()
        return scoped.python, scoped.source
    with _python_state_lock:
        epoch = _python_epoch

    def require_current():
        with _python_state_lock:
            if epoch != _python_epoch:
                raise _environment_changed()

    def default_chain():
        # 项目决定可能已经从默认变成指定（或反过来），不能只重试全局那一半。
        require_current()
        selected = select_worker_python()
        require_current()
        return selected

    if explicit_worker_python():
        # 显式选择还在：交给老链条（它会挑中这条，用不了就抛 `explicit_python_unusable`），
        # 不做任何自动决策。`explicit_worker_python()` 已把 `bootstrap.install()` 自建的那条
        # 排除在「显式」之外（#469：它是自动决策，不压过项目级环境）。
        return default_chain()
    configured = config.worker_python()
    if configured and _configured_source(configured) != SOURCE_MANAGED:
        # 设置里指定的那条已经不在了：`select_worker_python()` 会以 missing 收场——
        # 这里不许绕过它去做自动决策。（自建 venv 不在此列：它不是用户的选择。）
        return default_chain()
    record = projectenv.remembered_record(figures_dir)
    require_current()
    if record is not None and record.get("mode") == projectenv.MODE_DEFAULT_CHAIN:
        # 用户明确为这个项目选了默认链条：不发现、不体检、不采用项目 venv（FO-013）。
        return default_chain()
    if record is not None:
        remembered = record["path"]
        explicit_for_project = _stops_when_unusable(record)
        if not record.get("exists"):
            if explicit_for_project:
                raise _project_python_unusable(remembered, "missing", record)
            _invalidate_remembered(figures_dir, remembered, "missing", record)
        elif projectenv.generation_changed(record):
            # 采用时量到的环境代与路径上此刻的不是同一代（同一路径被删了重建）：授权给的是上一代环境，
            # 不是路径这个名字（ADR 0114 §四）。用户选的 → 停下来请他重新确认，不降级、不换别的；机器记的 → 作废
            if explicit_for_project:
                raise _project_python_unusable(remembered, "rebuilt", record)
            _invalidate_remembered(figures_dir, remembered, "rebuilt", record)
        else:
            target = _ProbeTarget.read(remembered)
            require_current()
            ok = _cached_verdict(remembered, target=target)
            if ok is None:
                # 轻量复检：venv 被删掉 / 被重建成另一个 Python 是常事，
                # 记住过不等于现在还成立。每个进程每条解释器（每个指纹）只做一次。
                try:
                    # 记着的是带叠加环境的内置 runtime 时，按内置的启动条件体检。
                    ok = _has_matplotlib_once(
                        remembered,
                        bundled=same_python(remembered, runtime.bundled_python()),
                        target=target,
                    )
                except launcher_mod.LauncherUnavailable as exc:
                    # 项目已选定 / 记住的环境：稳定码直接交给用户。不记体检结论、不作废记住的解释器、不静默换别的
                    raise _launcher_error(exc) from exc
                # 体检期间用户可以重新选择，甚至在原路径重建环境。旧成功不能给新环境背书，
                # 旧失败也不能删除用户刚保存的决定。作废时还会在写入事务内复查。
                current = projectenv.remembered_record(figures_dir)
                if record != current or target != _ProbeTarget.read(remembered):
                    raise _environment_changed()
                _record_verdict(remembered, ok, target=target)
            if ok:
                require_current()
                return remembered, remembered_source(figures_dir, remembered)
            if explicit_for_project:
                raise _project_python_unusable(remembered, "no_matplotlib", record)
            _invalidate_remembered(figures_dir, remembered, "no_matplotlib", record)
    if discover and projectenv.legacy_adoption_enabled():
        # 兼容开关（ADR 0114 §五）：只在旧模式下解析解释器时体检候选、只看健康就采用项目 venv。默认的检测模式
        # 由 `deprepair.decide_environment` 在解析**之前**按「能不能跑这个脚本」决定（ADR 0114 §六），确认模式只给建议
        require_current()
        outcome = projectenv.first_open_candidate(figures_dir, script)
        require_current()
        if outcome.get("ok"):
            python = outcome["python"]

            def unclaimed(current):
                require_current()
                return current is None

            if not projectenv.remember(
                figures_dir,
                python,
                automatic=True,
                trigger=projectenv.TRIGGER_FIRST_OPEN,
                health=outcome.get("health"),
                only_if=unclaimed,
            ):
                current = projectenv.remembered_record(figures_dir)
                if (
                    current
                    and current.get("automatic")
                    and current.get("trigger") == projectenv.TRIGGER_FIRST_OPEN
                    and same_python(current.get("path"), python)
                ):
                    # 两个并发首开启用了同一候选。只复核已落盘的决定，不再发现或改写。
                    return resolve_worker_python(figures_dir, script=script, discover=False)
                raise _decision_not_saved(figures_dir, None)
            require_current()
            note_project_python_ok(python)
            LOG.info("首开采用项目自带的环境: %s（%s）", python, figures_dir)
            return python, remembered_source(figures_dir, python)
    return default_chain()


def peek_worker_python(figures_dir: str | Path) -> tuple[str, str] | None:
    """项目**此刻已经定下来**的解释器，回 (路径, 来源)；没有回 None。**纯读：不起任何进程。**

    `resolve_worker_python(discover=False)` 名字里的 `discover=False` 只关掉了「发现 venv」，**没关掉**
    对「记住的解释器」的复检——`_has_matplotlib(remembered)` 会 `python -c "import matplotlib"`（每进程
    每条解释器一次），也会在体检不过时作废记录（写配置）。要的只是「此刻有哪条路径」的读者
    （静态扫描的目标解析器、脚本清单、导入即扫描）不该背这笔账：它们回答的是线索，不是「能不能用」。

    规则与 `resolve_worker_python` 的前三档同序，但只**读**：

    1. 全局显式（环境变量 / 设置里指定的）还在 → 它；
    2. 项目记住的（`projectenv.remembered_record`，纯 `stat`）：文件在就是它，不体检、不作废；
       `mode=default`（用户明确选回默认链条）= 没有项目级解释器；
    3. 否则 None——**不**落到 `select_worker_python()`（那条链会为选内置 runtime 起子进程体检）。

    回来的路径是**未核验的线索**：能不能用、装没装齐，是 T05 的明确检查动作，不是这里。
    """
    explicit = explicit_worker_python()
    if explicit is not None:
        return explicit
    record = projectenv.remembered_record(figures_dir)
    if record is None or record.get("mode") == projectenv.MODE_DEFAULT_CHAIN:
        return None
    if not record.get("exists"):
        return None
    path = record["path"]
    return path, remembered_source(figures_dir, path)


def peek_project_resolution(
    figures_dir: str | Path, *, snapshot: projectenv.DecisionSnapshot | None = None
) -> tuple[str, str] | None:
    """项目级决定此刻给出的 (路径, 来源)，与 `resolve_worker_python` 第 3 档同判据，但**只 stat、不体检**
    （T05：环境状态 API 打开项目就调，它回答的是线索，不是「能不能用」——能不能用是明确的核验）。

    * 没有项目级决定（含全局显式选择压过它、用户选回默认链条）→ None，调用方落到默认链条的读法；
    * 用户为本项目挑的（`automatic=False`）已不在 / 被重建成另一代 → 抛 `project_python_unusable`
      （与解析时同一个错、同一个 reason），**不降级**；
    * 机器记的（`automatic=True`）失效 → None（真正解析时会作废并回到默认链条；这里不写任何东西）。
    """
    if explicit_worker_python():
        return None
    configured = config.worker_python()
    if configured and _configured_source(configured) != SOURCE_MANAGED:
        return None
    record = projectenv.remembered_record(figures_dir, snapshot=snapshot)
    if record is None or record.get("mode") == projectenv.MODE_DEFAULT_CHAIN:
        return None
    remembered = record["path"]
    explicit_for_project = _stops_when_unusable(record)
    if not record.get("exists"):
        if explicit_for_project:
            raise _project_python_unusable(remembered, "missing", record)
        return None
    if projectenv.generation_changed(record):
        if explicit_for_project:
            raise _project_python_unusable(remembered, "rebuilt", record)
        return None
    return remembered, remembered_source(figures_dir, remembered)


def _stops_when_unusable(record: dict) -> bool:
    """这条项目记录失效（不在 / 被重建 / 体检不过）时是**停下来**报 `project_python_unusable`，还是作废它、
    回到「没决定过」重新决定。

    确认 / 旧模式：用户为本项目挑的（`automatic=False`）停下，请他重新确认，不降级、不换别的（ADR 0114 §四）。
    检测模式（默认，ADR 0114 §六）：一律作废、由自动检测重新决定——用户不选环境，「换到另一个能跑的」是检测的一个
    新决定：作废的事实进 `invalidated_decision()`（报告里说出来），会话指纹里的解释器 / 环境代随之变化，旧授权作废。"""
    if projectenv.adoption_mode() == projectenv.ADOPTION_DETECT:
        return False
    return not record.get("automatic", False)


def explicit_worker_python() -> tuple[str, str] | None:
    """正在生效的**全局显式**解释器：回 (路径, 来源)，没有回 None。

    这是「项目级决策会不会被压掉」的唯一判据（#465）：上面 1、2 两档只要
    **存在**就走老链条，第 3 档（项目记住的 / 用户为该项目挑的 / 依赖修复装进的
    受管环境）永远轮不到。依赖修复在提供安装目标之前先问这里——明知装进去也
    不会被用还照样装，用户看到的是「真的联网装了，渲染照样缺它」。

    **两条显式来源各自判**，不能 `env or configured` 短路：环境变量指向一条
    已经不存在的路径时（改过环境、跟着别的 shell 配置进来的老值），短路会让
    一条完全有效的设置里的解释器被跳过，自动决策于是压过了用户的显式选择。
    来源标签与 `select_worker_python()` 报的一致（`env_override` /
    `configured` / `managed_venv`）——界面按它决定给「恢复自动检测」还是
    「清掉环境变量后重启」。
    """
    env = worker_python_env()
    candidates: list[tuple[str | None, str]] = [(env, SOURCE_ENV)]
    configured = config.worker_python()
    if configured:
        source = _configured_source(configured)
        # `bootstrap.install()` 写进 config 的那条是**自动决策**不是用户的显式选择
        # （ADR 0018 §四的第 2 档说的是「设置里指定的」）：它不该压过项目级环境，
        # 更不该让缺包卡片走到「清掉它」——清掉它这台机器就没有渲染器了。
        # 它作为候选留在 `_prioritized_candidates()` 的老链条里，第 3 档之后才轮到。
        if source != SOURCE_MANAGED:
            candidates.append((configured, source))
    for explicit, source in candidates:
        if not explicit:
            continue
        try:
            if Path(explicit).exists():
                return explicit, source
        except OSError:
            continue
    return None


def _project_python_unusable(python: str, reason: str, record: dict) -> "WorkerError":
    why = {
        "missing": "这条路径已经不存在",
        "no_matplotlib": "它 import 不到 matplotlib（或起不来）",
        "rebuilt": "这条路径上的环境被重建过，已经不是你当时确认的那一个",
    }.get(reason, reason)
    err = WorkerError(
        f"为这个项目指定的解释器用不了：{why}（{python}）。"
        "Tavotto 不会自动换成别的环境：请在渲染环境设置里重新指定，或清除它回到自动选择。",
        code=PROJECT_PYTHON_UNUSABLE_CODE,
    )
    err.explicit = {
        "source": "project",
        "python": python,
        "reason": reason,
        "trigger": record.get("trigger", ""),
    }
    return err


#: 会话重建的原因（闭集，诊断日志按它放行明文）。
_REBUILD_REASONS = (
    "已死",
    "入口已变",
    "渲染解释器已变",
    "环境代已变",
    "改指表已变",
    "叠加环境已变",
    "副本已用过",
)


def _decision_not_saved(figures_dir: str | Path, expected: dict | None) -> WorkerError:
    if projectenv.remembered_record(figures_dir) != expected:
        return _environment_changed()
    return WorkerError(
        "项目环境设置未能保存，请检查设置文件是否可写和磁盘空间。",
        code=projectenv.ERROR_SAVE_FAILED,
    )


def _invalidate_remembered(figures_dir: str | Path, python: str, reason: str, record: dict) -> None:
    """自动记住的项目解释器已失效：作废记录（回到「没记住」），把事实留下。"""
    if not projectenv.forget(figures_dir, expected=record):
        raise _decision_not_saved(figures_dir, record)
    LOG.warning("项目自动记住的解释器已不可用（%s），作废并重新发现: %s", reason, python)
    key = projectenv._key(figures_dir)
    with _python_state_lock:
        _invalidated[key] = {
            "python": python,
            "reason": reason,
            "trigger": record.get("trigger", ""),
        }


def invalidate_remembered(
    figures_dir: str | Path, record: dict, reason: str = "cannot_run"
) -> None:
    """检测模式（ADR 0114 §六）作废它自己先前记下、现在已跑不了这个脚本的那条决定；作废的事实同样进
    `invalidated_decision()`，报告里说得出来。"""
    _invalidate_remembered(figures_dir, record.get("path", ""), reason, record)


def remembered_source(figures_dir: str | Path, python: str) -> str:
    """项目记住的这条解释器**是哪一档**：项目自带的还是 Tavotto 替它建的。

    两者都排在同一优先级上，但对用户与排障是两件事：项目 `.venv` 是**他的**
    环境（我们只是用它），受管环境是**我们的**（可删可重建）。同一个标签会
    让「重建 Tavotto 环境」这个动作显示在一个我们无权重建的环境上。
    """
    from . import managedenv

    # 记着的就是内置 runtime（带 ROOT 叠加层的组合，ADR 0079 修订 2026-10-21 b）：来源仍是内置——
    # worker 按内置的那一套起（摘 `PYTHONPATH`、`-B`），叠加层在其后
    if same_python(python, runtime.bundled_python()):
        return SOURCE_BUNDLED
    # 受管环境按代（U04）：任何一代的解释器都是「Tavotto 替它建的」
    if managedenv.is_managed_python(figures_dir, python):
        return SOURCE_MANAGED_PROJECT
    # 项目之外的解释器（用户为这个项目挑的 conda / 系统 Python，或从依赖
    # 修复面板采用的系统解释器，ADR 0044）：它既不是项目自带的也不归我们管，
    # 标成「项目自带的虚拟环境」会把一条 `/usr/bin/python3` 显示成 `.venv`。
    if not projectenv.project_relative(figures_dir, python):
        return SOURCE_SYSTEM
    return SOURCE_PROJECT_VENV


def note_project_python_ok(python: str) -> None:
    """登记「这条解释器刚整套体检过」，省掉下一次 `get()` 的轻量复检。

    `try_project_env()` 与依赖修复装完之后各调一次——两处都刚跑过比
    `_has_matplotlib` 严得多的检查。
    """
    _record_verdict(python, True)


def same_python(a: str | None, b: str | None) -> bool:
    """两条路径是不是同一个解释器。

    Windows 上大小写不敏感且 `/` 与 `\\` 等价：
    `C:/Users/张三/python.exe` 与 `C:\\Users\\张三\\Python.exe` 是同一个文件，
    按字符串比会当成两个，来源标签立刻错位。
    """
    from . import interpreterpath

    return interpreterpath.same_python(a, b)


def source_of(python: str) -> str:
    """这条解释器路径**属于**哪个来源——不做任何 import 探测。

    先认本次进程已经选中的那个（`select_worker_python()` 缓存了来源），
    否则按位置归类。之所以要能脱离缓存单独判断：环境状态 API 允许上层先拿到
    路径再问来源，而探测一次最多 30s，不能为了贴个标签再跑一遍。
    """
    import sys

    with _python_state_lock:
        choice = _worker_choice
    if choice and same_python(python, choice[0].python):
        return choice[1]
    if same_python(python, worker_python_env()):
        return SOURCE_ENV
    configured = config.worker_python()
    if same_python(python, configured):
        return _configured_source(python)
    if same_python(python, runtime.bundled_python()):
        return SOURCE_BUNDLED
    if not is_frozen() and same_python(python, sys.executable):
        return SOURCE_CURRENT
    return SOURCE_SYSTEM


def worker_source() -> str:
    """当前解释器的来源；还没选过就现选一次（选不出来回空串）。"""
    try:
        return select_worker_python()[1]
    except WorkerError:
        return ""


def reset_worker_python() -> None:
    """丢弃已缓存的解释器选择——改了设置或刚装完环境后必须调用，
    否则本次进程会一直用着旧的（或继续认为「找不到」）。

    项目级那半边（`projectenv` 的解析缓存、本模块的复检结果）一并清掉：
    用户刚把设置里的解释器改掉，项目侧还端着上一轮的结论就是两套答案。
    """
    global _worker_choice, _python_epoch
    reset_unreadable_installs()  # 换了环境：旧环境里「装过」的记账不再作数
    with _lock, _python_state_lock:
        _python_epoch += 1
        _worker_choice = None
        _project_python_ok.clear()
        _invalidated.clear()
    projectenv.reset_cache()


_execution_observer: Callable | None = None
_execution_state_lock = threading.Lock()
_EXECUTING_COMMANDS = frozenset(
    {"build", "render", "override", "export", "render_png", "preview_png"}
)
_BEFORE_EXECUTION_ERRORS = frozenset(
    {
        "unknown_session",
        "queue_full",
        "queue_superseded",
        "spawn_failed",
        "handshake_timeout",
        "bad_request",
    }
)


def register_execution_observer(callback: Callable | None) -> None:
    """Observe actual safe-worker executions as callback(worker, opaque_id).

    Calls may occur on a polling thread, before build finishes. Consumers must
    order by execution_started_ns(opaque_id), not pool generation (workerd may reopen).
    Observer failures never prevent the scientific execution itself.
    """
    global _execution_observer
    _execution_observer = callback


def execution_started_ns(execution_id: str) -> int:
    """Order the exact callback fact, independent of a worker's later mutable state."""
    return executionfact.started_ns(execution_id)


def _execution_state(worker) -> None:
    with _execution_state_lock:
        if not hasattr(worker, "_execution_lock"):
            worker._execution_lock = threading.RLock()
            worker._execution_watches = {}
            worker.execution_id = None
            worker.execution_started_ns = 0
            worker.execution_observation_unknown = False
            worker.execution_unknown_started_ns = 0


def _record_execution(worker, execution_id: str) -> None:
    started = executionfact.started_ns(execution_id)
    with worker._execution_lock:
        if started <= worker.execution_started_ns:
            return  # An older response must not overwrite a newer execution.
        worker.execution_id = execution_id
        worker.execution_started_ns = started
        worker.execution_observation_unknown = worker.execution_unknown_started_ns > started
        _clear_captured_inputs(worker)
    callback = _execution_observer
    if callback is not None:
        try:
            callback(worker, execution_id)
        except Exception:  # noqa: BLE001 — bookkeeping cannot block user code
            LOG.warning("Execution observer failed", exc_info=True)


def _clear_captured_inputs(worker) -> None:
    worker.last_captured_inputs = None
    worker.last_captured_build = None
    worker.last_captured_input_archive = None


def _input_declaration_payload(worker, command, payload: dict, *, expected=None) -> dict:
    if command not in _EXECUTING_COMMANDS:
        return payload
    from . import declaredinputs

    try:
        if expected is None:
            extension = declaredinputs.payload_for(worker)
        else:
            # `expected`（计划冻结的选择，Codex #1925 P2）：载荷构造就在这一次读里核对，
            # 检查之后存储再变报 Conflict——不是「unavailable」，build 不出门。
            extension = declaredinputs.payload_for(worker, expected_selection=expected)
    except declaredinputs.DeclaredInputsConflict:
        raise
    except declaredinputs.DeclaredInputsError:
        worker.last_input_declaration_issue = "unavailable"
        return payload
    worker.last_input_declaration_issue = None
    extension = copy.deepcopy(extension)
    replica = getattr(worker, "replica", None)
    if replica is not None and "input_declaration" in extension:
        extension["input_declaration"] = replica.input_declaration(extension["input_declaration"])
    return {**payload, **extension}


def _store_build_metadata(
    worker, response: dict, *, detached: bool = False, diagnostics: dict | None = None
) -> None:
    if detached:
        response = copy.deepcopy(response)
    worker.last_build_descriptors = list(response.get("descriptors") or [])
    targets = response.get("script_targets")
    worker.last_build_script_targets = targets if isinstance(targets, dict) else {}
    worker.last_build_pdf_pages = list(response.get("pdf_pages") or [])
    worker.last_build_runtime = _runtime_of(response)
    diagnostics = response if diagnostics is None else diagnostics
    attempts = diagnostics.get("redirected_write_attempts")
    worker.last_build_redirected_write_attempts = attempts if isinstance(attempts, list) else None
    locked = diagnostics.get("locked_writes")
    # 写已有文件被系统拒绝、改写进覆盖层的项目相对路径（worker `writetripwire.locked_writes`）：只给本机界面的胶囊
    worker.last_build_locked_writes = (
        [x for x in locked if isinstance(x, str)] or None if isinstance(locked, list) else None
    )
    sandbox_files = diagnostics.get("sandbox_files")
    worker.last_build_sandbox_files = sandbox_files if isinstance(sandbox_files, dict) else None
    inputs_read = diagnostics.get("inputs_read")
    worker.last_build_inputs_read = inputs_read if isinstance(inputs_read, dict) else None
    misses = response.get("probe_misses")
    worker.last_build_probe_misses = misses if isinstance(misses, list) else None
    worker.last_build_execution_id = response.get("execution_id")
    worker.last_build_artifact_probe = response.get("artifact_probe")
    worker.last_build_script_inputs = _script_inputs_of(response)
    sha = response.get("source_sha256")
    worker.last_build_source_sha256 = sha if isinstance(sha, str) else None


def _remember_build_response(worker, response: dict) -> None:
    # `replay_inputs` 是脚本读过的绝对路径（含项目外、用户目录）：只给导出重放判依赖用，从回包里**取走**，
    # 不进回包的任何读者（与 `external_modules` 同一纪律）。没带 = 当作看不全
    seen = response.pop("replay_inputs", None)
    worker.last_build_replay_inputs = seen if isinstance(seen, dict) else None
    if "captured_inputs" not in response:
        _store_build_metadata(worker, response)
        return
    with worker._execution_lock:
        if response.get("execution_id") != worker.execution_id:
            return
        capsule = worker.last_captured_build
        if capsule is not None and capsule["execution_id"] == worker.execution_id:
            _store_build_metadata(worker, capsule, detached=True, diagnostics=response)
        else:
            _store_build_metadata(worker, response)


def _accept_captured_inputs(worker, response: dict) -> None:
    """Accept a capture and its frozen build capsule only for the winning execution."""
    execution_id = response.get("execution_id")
    if not executionfact.valid_id(execution_id):
        return
    if "captured_inputs" not in response:
        with worker._execution_lock:
            if execution_id == worker.execution_id:
                _clear_captured_inputs(worker)
        return
    from . import inputdeclaration

    fact = inputdeclaration.validate_fact(
        response.get("captured_inputs"), execution_id=execution_id
    )
    archive = (
        inputdeclaration.validate_archive_descriptor(
            response.get("captured_input_archive"), fact=fact
        )
        if fact is not None
        else None
    )
    capsule = response.get("captured_build")
    required = {"execution_id", "runtime", "descriptors", "source_sha256"}
    optional = {"pdf_pages", "probe_misses", "artifact_probe", "script_inputs"}
    valid = (
        fact is not None
        and isinstance(capsule, dict)
        and required <= capsule.keys() <= required | optional
        and capsule["execution_id"] == execution_id
        and isinstance(capsule["runtime"], dict)
        and isinstance(capsule["descriptors"], list)
        and isinstance(capsule["source_sha256"], str)
        and re.fullmatch(r"[0-9a-f]{64}", capsule["source_sha256"]) is not None
        and capsule["source_sha256"] == fact["declaration"]["script"]["sha256"]
        and all(
            key not in capsule or isinstance(capsule[key], list)
            for key in ("pdf_pages", "probe_misses", "script_inputs")
        )
        and ("artifact_probe" not in capsule or isinstance(capsule["artifact_probe"], dict))
    )
    with worker._execution_lock:
        if execution_id != worker.execution_id:
            return
        if not valid:
            _clear_captured_inputs(worker)
            return
        pid = response.get("supervisor_child_pid")
        if isinstance(worker, WorkerdWorker) and type(pid) is int and pid > 0:
            worker.child_pid = pid
        capsule = copy.deepcopy(capsule)
        worker.last_captured_inputs = fact
        worker.last_captured_build = capsule
        worker.last_captured_input_archive = archive
        _store_build_metadata(worker, capsule, detached=True)
        worker.built = True
        worker.build_failed = False


def refresh_execution(worker) -> str | None:
    """Reconcile live request markers, including a build currently being cancelled."""
    _execution_state(worker)
    with worker._execution_lock:
        watches = list(worker._execution_watches.values())
    for watch in watches:
        watch.refresh()
    return worker.execution_id


def refresh_owner_execution(project_root, script, run_config=None) -> list:
    """Refresh existing safe sessions for one owner without acquiring/building one.

    Selected-artifact variants share the same owner. Inspect only trusted spec
    identity fields; private argv and key reconstruction are unnecessary.
    """
    root = os.path.normcase(os.path.realpath(project_root))
    with _lock:
        workers = []
        for worker in _workers.values():
            spec = getattr(worker, "spec", None)
            if (
                getattr(worker, "execution_replaces_current", False)
                and isinstance(spec, execspec.ExecutionSpec)
                and spec.profile == execspec.PROFILE_SAFE
                and spec.target_kind == execspec.TARGET_SCRIPT
                and os.path.normcase(os.path.realpath(spec.project_root)) == root
                and spec.target == script
                and (spec.run_config or None) == (run_config or None)
            ):
                workers.append(worker)
    for worker in workers:
        refresh_execution(worker)
    return workers


def execution_inflight_unobserved(worker) -> bool:
    """Temporary uncertainty only: a potentially executing dispatch lacks facts.

    This neither asserts actual entry nor permanently retires an owner. A caller
    can temporarily refuse old snapshots until a marker or reply resolves it.
    """
    _execution_state(worker)
    with worker._execution_lock:
        return any(
            watch.can_start and watch.sent and not watch.acknowledged and not watch.observed
            for watch in worker._execution_watches.values()
        )


def _stopped_execution(worker) -> None:
    refresh_execution(worker)
    with worker._execution_lock:
        for watch in worker._execution_watches.values():
            watch.mark_unknown()


class _ExecutionWatch:
    """Two independent facts: a reply, or a request-bound marker before user code.

    With neither fact after an in-flight transport failure, absence is unknown,
    not evidence that nothing ran. Rust's queued/in-flight `cancelled` shares one
    code, so that case is likewise unknown unless a marker resolves it.
    """

    def __init__(self, worker, command):
        _execution_state(worker)
        self.worker = worker
        # A live Python child cannot rebuild itself during a hot request; workerd
        # can transparently replace a child even while the parent still says built.
        self.can_start = not getattr(worker, "built", False) or isinstance(worker, WorkerdWorker)
        self.key = (
            uuid.uuid4().hex
            if command in _EXECUTING_COMMANDS and getattr(worker, "out_dir", None) is not None
            else None
        )
        self.sent = False
        self.sent_ns = 0
        self.acknowledged = False
        self.observed = False
        self.stop = threading.Event()
        self.thread = None

    def __enter__(self):
        if self.key is not None:
            with self.worker._execution_lock:
                self.worker._execution_watches[self.key] = self
            self.thread = threading.Thread(
                target=self._poll, name="tavotto-execution-observe", daemon=True
            )
            try:
                self.thread.start()
            except RuntimeError:
                # Thread exhaustion must not turn optional observation into a
                # scientific-run failure. Reply/final synchronous refresh remain.
                self.thread = None
                LOG.warning("Execution observation polling could not start", exc_info=True)
        return self

    def _poll(self):
        while not self.stop.wait(0.05):
            self.refresh()

    def refresh(self):
        if self.key is None:
            return
        value = executionfact.read(self.worker.out_dir, self.key)
        if value is not None:
            self.observed = True
            _record_execution(self.worker, value)

    def acknowledge(self, data):
        if not isinstance(data, dict) or "execution_id" not in data:
            return
        value = data["execution_id"]
        if value is None or executionfact.valid_id(value):
            self.acknowledged = True
        if executionfact.valid_id(value):
            self.observed = True
            _record_execution(self.worker, value)

    def mark_unknown(self):
        if (
            self.key is not None
            and self.can_start
            and self.sent
            and not self.acknowledged
            and not self.observed
        ):
            with self.worker._execution_lock:
                if self.sent_ns > self.worker.execution_started_ns:
                    self.worker.execution_unknown_started_ns = max(
                        self.worker.execution_unknown_started_ns, self.sent_ns
                    )
                    self.worker.execution_observation_unknown = True

    def __exit__(self, exc_type, exc, tb):
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=1.0)
        self.refresh()
        if exc_type is None or getattr(exc, "code", "") not in _BEFORE_EXECUTION_ERRORS:
            self.mark_unknown()
        if self.key is not None:
            with self.worker._execution_lock:
                self.worker._execution_watches.pop(self.key, None)
            try:
                executionfact.marker_path(self.worker.out_dir, self.key).unlink(missing_ok=True)
            except OSError:
                pass  # Disposable IPC; normal cache pruning owns eventual cleanup.


def _require_existing_execution(worker, expected) -> None:
    """Check observed parent state; the child repeats the authoritative check."""
    if not executionfact.valid_id(expected):
        raise WorkerError("expected_execution_id must be an execution fact.", code="bad_request")
    _execution_state(worker)
    with worker._execution_lock:
        if (
            not worker.built
            or getattr(worker, "_dead", False)
            or getattr(worker, "_evicted", False)
            or worker.execution_observation_unknown
            or worker.execution_id != expected
        ):
            raise WorkerError(
                "The existing Figure execution is unavailable.", code="svg_source_unavailable"
            )


def _check_existing_reply(worker, expected, response) -> None:
    _require_existing_execution(worker, expected)
    if response.get("execution_id") != expected:
        raise WorkerError(
            "The reply does not prove the requested execution.", code="svg_source_unavailable"
        )


def _open_replica(worker) -> None:
    """给这条会话建它独占的项目副本（ADR 0255，两条控制面共用）；不用副本时 `worker.replica` 是 None。

    `worker.spec` 仍是原项目（身份），执行换到副本。写回的隔离重放、MCP 的授权根照旧护着原项目的绝对路径；转换校验
    （影子脚本 / 改道区）有自己的写区，不叠副本。"""
    worker.replica = None
    if (
        not projectreplica.wanted()
        or worker.task_kind
        or worker.spec.script_source
        or writetripwire.has_redirect(worker.write_roots)
    ):
        return
    if outsidereach.rules_out_copy(worker.figures_dir, worker.script_name):
        LOG.info("本次运行不用项目副本: %s", "outside")
        return
    try:
        with _seg("project_copy_ms"):
            worker.replica = projectreplica.create(
                worker.figures_dir, recover=replicaputback.recover
            )
    except projectreplica.ReplicaUnavailable as exc:
        LOG.info("本次运行不用项目副本: %s", exc.reason)
        return
    try:
        worker.replica.expect_child()
        _note_run(worker)
    except OSError:
        # 记不下来就没法放回，用户的结果会丢：这次直接读原项目
        LOG.warning("项目副本的说明没写成，本次不用副本")
        discard_replica(worker)
        worker.replica = None


def _note_run(worker) -> None:
    """跑脚本之前写下放回的说明，上一遍的写入记账随之作废。"""
    if _isolated(worker):
        # 写回校验的重放：绝不放回。副本可能是正常运行交还的，它的说明还在，下次启动会当成没放完
        replicaputback.forget(worker.replica)
        return
    replicaputback.start(
        worker.replica,
        relative_lands=worker.spec.cwd_mode != execspec.CWD_SANDBOX,
        native=False,
        allowed=worker.write_roots,
    )


def _note_replica_child(worker) -> None:
    """记下在副本里跑的进程：Tavotto 崩了它可能还在跑，下次启动的清理要等它结束。

    记不下来就抛 `WorkerError`，调用方停掉刚起的进程：不能让一个谁也不知道的进程在副本里写。"""
    pid = getattr(worker, "child_pid", None)
    if worker.replica is None or not pid:
        return
    try:
        worker.replica.note_child(pid)
    except OSError as exc:
        LOG.warning("副本里的进程号没记下来，不运行: %s", type(exc).__name__)
        error = WorkerError(f"Failed to start Python worker: {exc}", code="spawn_failed")
        error.extra = {"request_sent": False, "errno": exc.errno}
        raise error from exc


def _begin_settling(worker) -> None:
    """又要跑一遍脚本：上一遍的放回结论作废。"""
    worker.replica_settled = False
    worker.last_build_kept_aside = None
    worker.last_build_failed_writes = None
    if (replica := getattr(worker, "replica", None)) is not None and not _isolated(worker):
        try:
            replicaputback.run_again(replica)
        except (OSError, ValueError) as exc:
            LOG.warning("上一遍的放回结论没能撤掉: %s", type(exc).__name__)


def _isolated(worker) -> bool:
    return writetripwire.split_isolation(worker.write_roots or ())[1] is not None


def settle_replica(worker, *, completed: bool, final: bool = True, heard: bool = True) -> None:
    """这次运行到头了：结果放回项目（ADR 0255 第三期）。进程还在写时不许调；`final` 同 `put_back`。绝不抛。

    `heard` 为假 = 这一刻没有出图回包能把「没存进去」带给用户：记下来，同一个项目下一次出图时说。"""
    replica = getattr(worker, "replica", None)
    if replica is None or replica.done or _isolated(worker):
        return
    # 输入变了、正在被新会话取代的：旧结果不改写已有文件
    stale = getattr(worker, "_retiring", False) and not getattr(worker, "_evicted", False)
    report = replicaputback.put_back(
        replica,
        completed=completed and not stale,
        allowed=worker.write_roots,
        final=final,
    )
    worker.replica_settled = True
    # 原生会话脚本结束与进程退出各放一次：接着记，不清掉前一次的
    worker.last_build_kept_aside = [
        *(getattr(worker, "last_build_kept_aside", None) or []),
        *({"file": file, "saved_as": side} for file, side in report.kept_aside),
    ]
    if not heard:
        replicaputback.tell_later(replica.project, [*report.locked, *report.failed])
    earlier = replicaputback.take_late(replica.project) if heard and completed else []
    # 第二次又没放成的不重复计数；第二次放成了的不再说没存进去
    for name, rows in (
        ("last_build_locked_writes", report.locked),
        ("last_build_failed_writes", [*report.failed, *earlier]),
    ):
        before = getattr(worker, name, None) or []
        merged = dict.fromkeys([*before, *rows])
        setattr(worker, name, [f for f in merged if f not in report.written] or None)


def release_replica(worker) -> None:
    """进程**确认退出**后交还副本（幂等），留给下次运行增量同步。"""
    replica = getattr(worker, "replica", None)
    if replica is not None:
        if not getattr(worker, "replica_settled", False):
            settle_replica(worker, completed=False, heard=False)  # 跑到一半被停下的
        replicaputback.keep_unsaved(replica)
        projectreplica.release(replica)


def discard_replica(worker) -> None:
    """删掉副本（幂等）：起进程失败、或旧进程是不是真退了说不清时用，绝不留给别的运行。

    删不掉只记日志：关停不许因它失败，下次启动 `sweep` 再清。"""
    replica = getattr(worker, "replica", None)
    if replica is None or replica.done:
        return
    replica.done = True
    if replica.unsaved or replica.unsure:
        return  # 还有结果没放回：留给下次启动的 `sweep`
    try:
        replica.discard()
    except (OSError, ValueError) as exc:
        LOG.warning("项目副本没删掉: %s", type(exc).__name__)


def _build_in_copy(worker, send):
    """发一次 build。副本里存图是真写，会遇到不用副本时遇不到的错（文件夹不存在、新版 matplotlib 删掉的参数），先照样抛给脚本；

    整次运行失败、期间又抛过这种错的，把副本恢复原样重跑一次，那一遍存不成只登记（ADR 0255）。不去猜脚本接不接得住。"""
    try:
        return send()
    except WorkerError as exc:
        raised = exc.extra.pop(figcapture.SAVE_RAISED_IN_COPY, False)
        if exc.code in outsidereach.MISSING_CODES and not _isolated(worker):
            # 缺的可能在项目上一级，副本里够不着：下一次不用副本；那样也缺，就是真的没有
            if getattr(worker, "replica", None) is not None:
                outsidereach.avoid_next(worker.figures_dir, worker.script_name)
            else:
                outsidereach.forget(worker.figures_dir, worker.script_name)
        if not raised or getattr(worker, "replica", None) is None or not worker.alive():
            raise
        try:
            worker.replica = projectreplica.restore(worker.replica)
            _note_run(worker)
        except (projectreplica.ReplicaUnavailable, OSError) as why:
            LOG.info("副本恢复不了，不重跑: %s", type(why).__name__)
            raise exc from None
        LOG.info("存图失败让脚本没跑完，按只登记重跑一次: %s", worker.script_name)
    return send()


class EngineWorker:
    def __init__(
        self,
        script_name: str,
        figures_dir: str,
        entry: str,
        base_dir: Path | None = None,
        *,
        artifact_source=None,
        run=None,
        pinned: EnvironmentDecision | None = None,
        write_roots=None,
        task=None,
    ):
        self.task_kind = task
        self.script_name = script_name
        self.figures_dir = figures_dir
        self.entry = entry
        self.artifact_source = figcapture.selected_artifact_context(artifact_source)
        #: #898：写入根绊线的授权根（None = 不装，GUI / CLI 的旧行为）。会话的整个生命周期里不变，
        #: 是池键 / 缓存目录的一段（`_worker_key`），冷重放（`one_shot`）取同一份。
        self.write_roots = None if write_roots is None else tuple(write_roots)
        #: T03：这条会话冻结的运行配置（`execspec.RunSelection`；None = 没给参数，旧行为）。会话的整个生命周期
        #: 里它不变——冷重放（`one_shot`）、导出、写回重放都从这里取，不读"项目最新配置"。
        self.run = run
        # Isolated one_shot/writeback verification must not retire the hot source.
        self.execution_replaces_current = base_dir is None
        self.artifact_admission_lock = threading.Lock()
        # `base_dir` 只给一次性 worker（`one_shot()`）用：与热会话共用 out/
        # 会让重放的 manifest/SVG 盖掉用户正在看的那份。池里的会话永远走
        # `_cache_slug`，同一项目里的不同脚本也必须各用各的目录。
        base = base_dir or _worker_base(
            figures_dir,
            script_name,
            self.artifact_source,
            run,
            self.write_roots,
            **({"task": task} if task else {}),
        )
        self.base = base
        self.out_dir = base / "out"
        self.sandbox = base / "sandbox"
        self.export_dir = base / "export"
        self.log_path = base / "worker.log"
        base.mkdir(parents=True, exist_ok=True)
        self._touched = 0.0
        self._touch()  # mkdir 对已存在的目录不动 mtime，见 _touch
        self.rev = 0  # 每次 override 递增，用于前端缓存穿透
        # 这一代的序号：同一 (项目, 脚本) 每重建一次 +1，随每个请求发给 worker
        # 并原样回显（worker 不理解它，校验归调用方/未来的 supervisor）。
        #: 起会话这一刻：之后动过的输入，不能当成这条会话装着的那份（`rendermemo.take_stamp`）
        self.spawned_ns = time.time_ns()
        self.generation = _next_generation(
            _worker_key(
                figures_dir,
                script_name,
                self.artifact_source,
                run,
                **_roots_kw(self.write_roots),
                **({"task": task} if task else {}),
            )
        )
        # spawn 那一刻脚本文件的内容指纹（写回前的「脚本变更防线」比对基准）
        with _seg("fingerprint_ms"):
            self.script_sha1 = "" if task else script_sha1(figures_dir, script_name)
        #: 这条会话上最后一次 `override()` 的规范 patch 哈希（build 之后是空列表）。
        #: 写回时据此判断「热态手里的这份 manifest 是不是同一组 patches 出的」。
        self.last_patch_hash = ""
        #: **按 stem** 记的同一件事，见 `stem_patch_hash()`。
        self.last_patch_hash_by_stem: dict[str, str] = {}
        self.lock = threading.Lock()
        self.progress = ProgressListeners()
        self.built = False
        _execution_state(self)
        #: 上一次**跑完的** build 是失败的（`built=False` 分不出「还没 build / 正在 build」与「build 过但失败了」，
        #: 复用前的工作目录门只管后者——Codex #599 P2）。成功那一刻清掉。
        self.build_failed = False
        #: 最近一次 build 响应里的 CapturedFigureDescriptor payload 列表。
        #: RuntimeFigureAsset 的 cache 物化从这里取（app 层复制预览文件 +
        #: 描述符即可），**不必为拿描述符再跑一次脚本**。
        self.last_build_descriptors: list = []
        #: 本次 build 里写进 `PdfPages` 的摘要（`figcapture.PdfPagesLedger.summary`；写回守卫用，#1370）
        self.last_build_pdf_pages: list = []
        #: 最近一次 build 响应里 worker 自报的运行时事实（`figsession.runtime_report`，
        #: ADR 0053）；老 worker 没带就是 None——回执据此标 partial，不补不猜。
        self.last_build_runtime: dict | None = None
        self.last_build_redirected_write_attempts: list[str] | None = None
        self.last_build_locked_writes: list[str] | None = None
        self.last_build_sandbox_files: dict | None = None
        self.last_build_inputs_read: dict | None = None
        self.last_build_execution_id: str | None = None
        self.last_used = time.time()
        # 这一代从日志的哪个字节开始（append 模式，目录跨代复用）
        self._log_offset = start_log_generation(self.log_path)
        # **项目级**解释器决策：同一台机器上 A 项目可能用内置 runtime，
        # B 项目用它自己的 .venv（ADR 0018）。两条控制面都从这一个出处取。
        with _seg("resolve_python_ms"):
            python, self.python_source = _resolve_for_worker(
                figures_dir, None if task else script_name, pinned
            )
        self.python = python
        #: 启动方式（P09）：解释器路径的纯函数。None = 直接启动；`CondaLauncher` = 用 Conda 激活后的环境变量启动（仍是直接子进程）
        self.launcher = launcher_mod.launcher_for_interpreter(python)
        #: 起会话那一刻这条解释器所在环境的「代」：写回重放 / 冷重放据此钉住热会话自己的环境
        with _seg("env_probe_ms"):
            self.python_generation = projectenv.environment_generation(python)
            #: 起会话那一刻的 Conda 环境版本（成功记录用起会话时的值，不用收口时的）
            self.env_state = launcher_mod.env_state_of(python)
            #: 起会话那一刻的完整启动上下文（直接启动 / Conda 激活 + conda + prefix + 环境版本）：钉下的决定与它比
            self.launch_context = launcher_mod.context_key(python)
        #: 随解释器记着的叠加环境（ROOT，`rootenv`）：钉下的决定带着它就只认它，否则读项目记录。
        #: 起进程时叠在 Conda 激活之后；会话复用前核对（`acquire` 的"叠加环境已变"）
        self.env_overlay = _overlay_for(figures_dir, python, pinned)
        #: 代次键（路径 + 安装内容指纹），不是身份键：同一路径的 ROOT 被原地升级后，热会话还握着旧库，不能复用
        self.env_overlay_key = rootenv.generation_of(self.env_overlay)
        # 内置 runtime 装在安装目录里（可能是 Program Files），一个字节都不往
        # 那儿写：.pyc 与 matplotlib 字体缓存改道到数据目录。Tavotto 自己的环境
        # （受管环境 / worker-env）的缓存同样落回数据目录（`runtime.owned_env`）。
        # 用户自己的环境不动——那是他的地盘，我们没资格替他改 MPLCONFIGDIR。
        bundled = self.python_source == SOURCE_BUNDLED
        env = worker_env(python, self.python_source)
        # `-B`：内置 runtime 装在安装目录里（可能是 Program Files），
        # 一个 .pyc 都不往那儿写。.pyc 已在构建期编好随包发出，`-B` 只禁写不禁读。
        # 别的解释器只在启动期 `-B`，worker 装好项目字节码守卫后放开（`runtime.worker_args`，#736）。
        args = runtime.worker_args(bundled=bundled)
        # 改指表的代次与规则同一刻取（ADR 0106 §五）：代次跟着会话走，落地前核对、复用前核对
        with _seg("fingerprint_ms"):
            self.remap_generation, remap_rules = (
                (None, []) if task else inputremap.snapshot(figures_dir)
            )
        # 执行语义收进唯一模型（ADR 0014 §0）：argv 由 `execspec.worker_argv`
        # 独家产出，workerd 的 spawn 规格吃的是同一份（同源看护在
        # `test_workerd_pool.py`）。`spec.env` 只存**增量**（序列化形态）；
        # Python 池的 Popen 仍用全量 `child_env()`（含摘除敌意变量），
        # 那是本控制面的机制细节，不属于执行语义。
        self.spec = execspec.safe_spec(
            script_name,
            str(figures_dir),
            entry,
            interpreter=python,
            sandbox=str(self.sandbox),
            env=worker_env(python, self.python_source, base={}),
            # 项目级「在脚本目录里运行」（ADR 0047）：两条控制面与 one_shot 都从
            # 这一个出处取——写回的重放必须和热态用同一个 cwd。
            cwd_mode=execspec.CWD_SANDBOX if task else workdir.mode_for(figures_dir),
            # ADR 0106：用户指认过的只读改指表，三条 spawn 路径同一个出处（与代次同一刻取）
            input_remap=remap_rules,
            write_roots=self.write_roots,
            # ADR 0154：用户选了「跳过这个文件夹」的目录，三条 spawn 路径同一个出处（`pathignore.paths_for`）
            ignored_paths=() if task else pathignore.paths_for(figures_dir),
            task=task,
            **execspec.run_kwargs(run),
        )
        LOG.info(
            "worker 启动: %s（entry=%s，解释器来源=%s）",
            script_name,
            entry,
            logsafe.known(self.python_source, SOURCE_LABELS),
        )
        try:
            with _seg("spawn_ms"):
                popen_env = launch_env(
                    self.launcher,
                    python,
                    env,
                    self.env_overlay,
                    bundled=bundled,
                    # 固定的图表任务 worker 不叠（它不跑用户脚本）
                    run_env=None if task else runenv.for_project(figures_dir),
                )
        except launcher_mod.CaptureDeferred:
            raise  # 持锁起会话时缓存没命中：交回 `acquire` 出锁预热再来
        except launcher_mod.LauncherUnavailable as exc:  # 激活取环境失败：稳定码，什么都没起
            raise _launcher_error(exc) from exc
        _open_replica(self)
        if self.replica is not None and (names := runenv.for_project(figures_dir)["set"]):
            popen_env = self.replica.run_env(popen_env, names)
        spawn_t0 = time.perf_counter()
        argv = execspec.worker_argv(
            self.replica.execution_spec(self.spec) if self.replica else self.spec,
            worker_py=WORKER_PY,
            out_dir=self.out_dir,
            runtime_args=args,
            guard_root=self.replica.project if self.replica else None,
        )
        self._log = open(self.log_path, "ab", buffering=0)
        try:
            self.proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._log,
                # Conda 激活增量只进这一次 Popen 的 env，不进 `self.spec`（spec 会进回执 / 调试载荷）
                env=popen_env,
                text=True,
                bufsize=1,
                # 显式 UTF-8：text=True 默认跟随系统区域编码，Windows 上是 cp1252/
                # cp936，读 worker 回来的中文/µ/⁻¹ 会解码失败。worker 侧同样钉死。
                # `surrogateescape` 不是 `replace`：坏字节要看得出来，见 `_BAD_BYTES`。
                encoding="utf-8",
                errors="surrogateescape",
                creationflags=runtime.CREATE_NO_WINDOW,
            )
        except OSError as exc:
            self._log.close()
            discard_replica(self)
            error = WorkerError(f"Failed to start Python worker: {exc}", code="spawn_failed")
            error.extra = {"request_sent": False, "errno": exc.errno}
            raise error from exc
        except BaseException:
            self._log.close()
            discard_replica(self)
            raise
        try:
            _note_replica_child(self)
        except WorkerError:
            self._dead = True
            self.proc.kill()
            if self._wait_until_exited(_REAP_TIMEOUT):
                discard_replica(self)
            self._close_handles()
            raise
        cur = getattr(_TRACE, "cur", None)
        if cur is not None:
            cur["spawn_ms"] = cur.get("spawn_ms", 0.0) + (time.perf_counter() - spawn_t0) * 1000

    #: 逻辑死标记。**`poll()` 一个人说了不算**：`Popen.kill()` 只发信号，不等
    #: 进程真的退出，紧接着的 `poll()` 完全可能还回 None。那个窗口里别的线程
    #: 调 `get()` 会把这条已经判死的 worker 当成可用的复用掉——正是这条标记要
    #: 消除的竞态。workerd 那侧的会话本来就用逻辑标记（`alive() → not _dead`），
    #: 两条控制面在「还活着吗」这件事上必须给出同一个答案。
    _dead = False
    _fenced = False
    #: 这条会话独占的项目副本（ADR 0255）；None = 直接在原项目上跑
    replica: projectreplica.Replica | None = None
    #: **只属于 LRU 淘汰**（`acquire`）：池因 `MAX_ALIVE` 把这条会话摘掉并起线程优雅关停。它在摘除时、
    #: `shutdown` 命令发出**之前**就置上，所以排在 `w.lock` 后面的老引用持有者拿到锁时能认出「池为了腾位置
    #: 收的、什么都没执行过」，一个字节不写、带 `extra["evicted"]`，调用方换一条会话重试是安全的
    #: （见 `_request_observed`）。与 `_dead`（worker 逻辑死亡）的差别：这是池的主动行为；与其余关停路径
    #: （`force_kill` 的取消 / 超时 / 看门狗、失效重建、切项目、整体关停）的差别：那些**不**置它——用户
    #: 取消的脚本、超时的脚本绝不能被自动重取会话再跑一遍。
    _evicted = False
    #: 这条会话只被后台补渲染（`PURPOSE_NEIGHBOUR`）用过、没有前台请求碰过它：淘汰时排在所有前台会话之前。
    _background_only = False
    #: `acquire` 刚交出去、调用方还没发第一条请求时有效的租约截止（`time.monotonic()`）；见 `ACQUIRE_LEASE`。
    _lease_until = 0.0
    #: 正握着这条会话在用的调用方数（`hold()`）；>0 时 LRU 淘汰跳过它。
    _holds = 0
    #: 脚本 `input()` 怎么答（ADR 0099 §五）：None = 池会话（记住的答案 / 问界面 / 立即报错）；
    #: `inputbroker.ReplayAnswers` = 写回的一次性重放，只按热态用过的答案严格重放。
    script_input_policy = None
    #: 最近一次 build 实际用到的每一问（build 响应的 `script_inputs`；口令那一问没有值，T08）。
    last_build_script_inputs: list = []
    #: 最近一次成功 build **实际读到并执行**的脚本字节的 sha256（worker 自报，build 响应的 `source_sha256`）；
    #: 没 build / build 失败 / 老 worker 没带 = None。TAF 改图验证比的是它，不是 spawn 时采样的 `script_sha1`。
    last_build_source_sha256: str | None = None
    last_captured_inputs: dict | None = None
    last_captured_build: dict | None = None
    last_captured_input_archive: dict | None = None
    last_input_declaration_issue: str | None = None
    #: 最近一次 build 每一问的去向计数（`inputbroker.InputFacts`）与它绑定的执行转录（只有 id 与计数）。
    last_input_facts: dict | None = None
    #: 最近一次 build 响应里沙盒落空的探路调用（#1254）：build 成功但图可能是空的时，渲染 / 试运行据此挂 `workdir_hint`
    last_build_probe_misses: list | None = None
    last_input_transcript: dict | None = None

    def alive(self) -> bool:
        return not self._dead and self.proc.poll() is None

    @property
    def child_pid(self) -> int | None:
        """自己起的那个 worker 进程的 pid（回执核「自报来自这一条会话」用，ADR 0070）。"""
        pid = getattr(getattr(self, "proc", None), "pid", None)
        return int(pid) if isinstance(pid, int) and pid > 0 else None

    def _touch(self) -> None:
        """把「最后使用时间」落到缓存根目录的 mtime 上（节流 _TOUCH_INTERVAL）。

        `last_used` 只活在内存里，进程一退就没了；而 `mkdir(exist_ok=True)` 对
        已存在的目录是空操作，**不更新 mtime**——不落盘的话目录 mtime 永远停在
        第一次创建那一刻，`prune_engine_cache()` 会把用了几个月的高频项目判成
        「最久未用」优先删掉，比不清理更糟。
        写不进去（只读介质 / 权限）就算了：清理是治理手段，不值得让渲染失败。
        """
        import os

        now = time.time()
        if now - self._touched < _TOUCH_INTERVAL:
            return
        self._touched = now
        try:
            os.utime(self.base, None)
        except OSError:
            pass

    def _log_tail(self, n: int = 30) -> str:
        # 偏移带默认值：协议用例用 `__new__` 绕过构造器造 worker
        text = _log_tail_from(self.log_path, getattr(self, "_log_offset", 0), n)
        return self.replica.to_project(text) if self.replica else text

    @contextlib.contextmanager
    def _request_lock(self, timeout):
        if getattr(self, "task_kind", None) is not None:
            if not self.lock.acquire(timeout=timeout):
                raise self._timeout_error(timeout, timeout, False)
        else:
            self.lock.acquire()
        try:
            yield
        finally:
            self.lock.release()

    def _send_request(self, envelope, timeout):
        """Shared pipe write; fixed-task frames and blocked writes stay bounded."""
        limit = chartwire.MAX_FRAME_BYTES if getattr(self, "task_kind", None) else None
        line = json.dumps(envelope, ensure_ascii=False, allow_nan=False) + "\n"
        if limit is not None and len(line.encode("utf-8")) > limit:
            raise WorkerError("Worker request byte budget exceeded", code="svg_resource_limit")
        failures = []

        def write():
            try:
                self.proc.stdin.write(line)
                self.proc.stdin.flush()
            except (OSError, ValueError) as exc:
                failures.append(exc)

        writer = threading.Thread(target=write, daemon=True, name="tavotto-worker-write")
        writer.start()
        writer.join(timeout)
        if writer.is_alive():
            self._dead = True
            self._kill_now()
            writer.join(_SHUTDOWN_JOIN_TIMEOUT)
            raise self._timeout_error(timeout, timeout, False)
        if failures:
            raise failures[0]

    def _readline(self, timeout: float, *, idle: float | None = None) -> str:
        """带超时读一行回应；超时即杀掉 worker 并抛错。

        两种判死方式：

        * `idle=None`（热态操作）——平坦上限，等满 `timeout` 就判死；
        * `idle=<秒>`（build，ADR 0050）——**静默看门狗**：只要 `worker.log`
          还在长，就一直等下去；连着 `idle` 秒一个字节都没多出来才判死。
          `timeout` 退化成兜底上限（拦一直打印的死循环）。

        超时用「读线程 + join」而不是 `select`：Windows 的 select 只接受 socket，
        对管道直接 WinError 10038，而这条路径必须跨平台一致。

        kill 之后读线程会立刻读到 EOF 退出，不会泄漏；被杀的 worker 留在池里
        也无妨——下一次 `get()` 看到它已死就地重建（状态未知的会话绝不复用）。
        """
        box: list[str] = []

        def read() -> None:
            try:
                limit = chartwire.MAX_FRAME_BYTES if getattr(self, "task_kind", None) else None
                line = (
                    self.proc.stdout.readline(limit + 1) if limit else self.proc.stdout.readline()
                )
                box.append(line)
            except (OSError, ValueError):  # 进程被杀后管道关闭
                box.append("")

        t = threading.Thread(target=read, daemon=True, name="mm-worker-read")
        t.start()
        waited, silent_for = self._wait_with_watchdog(t, timeout, idle)
        if t.is_alive():
            LOG.warning(
                "worker 请求超时（等了 %.0fs，静默 %.0fs），强制 kill: %s",
                waited,
                silent_for,
                self.script_name,
            )
            self._dead = True
            self._kill_now()
            raise self._timeout_error(waited, silent_for, idle is not None)
        line = box[0] if box else ""
        limit = chartwire.MAX_FRAME_BYTES if getattr(self, "task_kind", None) else None
        if limit and (
            len(line) > limit or len(line.encode("utf-8", errors="surrogateescape")) > limit
        ):
            self._dead = True
            self._kill_now()
            raise WorkerError("Worker response byte budget exceeded", code="svg_resource_limit")
        return line

    def _wait_with_watchdog(
        self, t: threading.Thread, timeout: float, idle: float | None
    ) -> tuple[float, float]:
        """等这条读线程；回 (总共等了多久, 最后一次有输出到现在多久)。

        `idle` 给了就分片等，每片看一眼日志大小——**长大了就把静默计时清零**。
        没给就一次 `join(timeout)`，与看门狗登场之前逐字节相同。
        """
        started = time.monotonic()
        if idle is None:
            t.join(timeout)
            return time.monotonic() - started, 0.0
        size = _log_size(self.log_path)
        last_progress = started
        while True:
            now = time.monotonic()
            silent_for = now - last_progress
            if not t.is_alive() or silent_for >= idle or (now - started) >= timeout:
                return now - started, silent_for
            t.join(min(_PROGRESS_POLL, idle - silent_for, timeout - (now - started)))
            grown = _log_size(self.log_path)
            if grown != size:
                # 脚本还在往前跑（worker 的 stderr 与脚本的 stdout 都落在这里）
                size, last_progress = grown, time.monotonic()
                self.progress.note_growth(last_progress)

    def _timeout_error(self, waited: float, silent_for: float, is_build: bool) -> "WorkerError":
        """超时的用户可读形态。**说的是判据本身**，不是一个抽象的秒数上限。

        看门狗判死时，用户下一步要做的事写在错误里：展开输出看它最后停在哪。
        日志尾部本来就随 `traceback_text` 一起给了。
        """
        if not is_build:
            return WorkerError(
                f"渲染超时（等了 {int(waited)} 秒）。脚本可能陷入死循环，"
                f"或这一步本身极慢；渲染会话已重启，可以重试。"
                f"若每次都卡在同一步，请检查 {self.script_name} 里的耗时代码。",
                self._log_tail(),
                code="worker_timeout",
            )
        if silent_for >= BUILD_IDLE_TIMEOUT:
            return WorkerError(
                f"{self.script_name} 连着 {int(silent_for / 60)} 分钟没有任何输出，"
                f"当作卡住处理，渲染会话已重启。展开下面的输出看它最后停在哪一步；"
                f"如果它本来就要静默算很久，在那一段里打一行进度输出，"
                f"Tavotto 就会一直等下去。",
                self._log_tail(),
                code=BUILD_TIMEOUT_CODE,
            )
        return WorkerError(
            f"{self.script_name} 已经跑了 {int(waited / 3600)} 小时还没结束，到了上限，"
            f"渲染会话已重启。它一直有输出，所以不是卡死——多半是循环停不下来。"
            f"展开下面的输出看它在重复什么。",
            self._log_tail(),
            code=BUILD_TIMEOUT_CODE,
        )

    def _envelope(self, obj: dict) -> dict:
        return build_envelope(obj, generation=self.generation, revision=self.rev)

    def _kill_now(self) -> None:
        """Retire an unknown session, retaining its fence until exit is confirmed."""
        self._terminate_and_reap(graceful=False)

    def _check_envelope(self, resp: dict, rid: str) -> None:
        """响应必须是对这条请求的回答，否则这个会话已经错位了。

        管道是串行的，回显对不上只有两种可能：worker 少回/多回了一条，
        或者对面根本不是我们以为的那个实现。两种都意味着**后续所有响应都
        对不上号**——继续用下去，用户会看到 A 图的 manifest 落到 B 图上。
        杀掉重建是唯一安全的处置（下一次 `get()` 自动起新的）。
        """
        got = resp.get("request_id")
        ver = resp.get("protocol_version")
        if got == rid and ver == PROTOCOL_VERSION:
            return
        self._kill_now()
        detail = f"protocol_version={ver!r}" if got == rid else f"request_id={got!r}，期待 {rid!r}"
        raise WorkerError(
            f"渲染会话协议错乱（{detail}）。会话已重启，可以重试。",
            self._log_tail(),
            code="protocol_mismatch",
        )

    def _parse_line(self, line: str) -> dict:
        """协议管道上的一行 → 响应对象；不是合法 UTF-8 / 不是 JSON 都是 `protocol_mismatch`。

        与 workerd 读线程同一口径（`worker.rs`：先 `from_utf8` 再 `serde_json`）：
        坏字节是「管道上有垃圾」，进程没死，但这一行不能当响应收——它可能是一条
        被 C 扩展往 fd 1 写的几个字节篡改过的、request_id 对得上的合法信封。
        杀掉重建：管道是串行的，垃圾之后的每一行都不知道对不对得上号。
        """
        if _BAD_BYTES.search(line):
            reason = "渲染进程往协议管道里写了非 UTF-8 的字节，会话已重启。"
        else:
            try:
                resp = json.loads(line)
            except json.JSONDecodeError:
                reason = "渲染进程往协议管道里写了非 JSON 的内容，会话已重启。"
            else:
                if isinstance(resp, dict):
                    if self.replica and self.replica.token in line:
                        resp = self.replica.map_back(resp)
                    return resp
                reason = "渲染进程往协议管道里写了非 JSON 对象的内容，会话已重启。"
        self._kill_now()
        shown = line.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
        raise WorkerError(reason, shown[:400], code="protocol_mismatch")

    def _error_of(self, resp: dict) -> WorkerError:
        """v1 错误信封 → WorkerError（legacy 的扁平形状一并兼容）。"""
        err = resp.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or "worker 错误"
            tb = err.get("traceback", "")
            code = err.get("code", "")
        else:
            msg = err or "worker 错误"
            tb = resp.get("traceback", "")
            code = ""
        _note_external_modules(self, err, failed=True)
        # missing_dependency 优先于协议 code：worker 那边它只是一个普通的
        # script_error，但对用户来说「缺包」是完全不同的一件事（有可执行出口）。
        engine_mod = missing_engine_module(f"{msg}\n{tb}")
        if engine_mod:
            exc = _engine_files_incomplete_error(engine_mod, tb)
            exc.script_name = self.script_name
            return exc
        tex = _tex_error(msg, tb, err if isinstance(err, dict) else None)
        if tex is not None:
            tex.script_name = self.script_name
            return tex
        foreign = foreign_abi_error(
            msg,
            tb,
            err if isinstance(err, dict) else None,
            project=getattr(self, "figures_dir", ""),
        )
        if foreign is not None:
            foreign.script_name = self.script_name
            foreign.python_source = getattr(self, "python_source", "") or ""
            return foreign
        blocked = os_policy_block_error(msg, tb, err if isinstance(err, dict) else None)
        if blocked is not None:
            blocked.script_name = self.script_name
            blocked.python_source = getattr(self, "python_source", "") or ""
            return blocked
        unreadable = unreadable_folder_error(
            msg,
            tb,
            err if isinstance(err, dict) else None,
            project=getattr(self, "figures_dir", ""),
            python=getattr(self, "python", ""),
        )
        if unreadable is not None:
            unreadable.script_name = self.script_name
            unreadable.python_source = getattr(self, "python_source", "") or ""
            return unreadable
        image = image_format_error(msg, tb, err if isinstance(err, dict) else None)
        if image is not None:
            image.script_name = self.script_name
            image.python_source = getattr(self, "python_source", "") or ""
            return image
        mod = missing_module(f"{msg}\n{tb}")
        structured, structured_mod = structured_missing_dependency(err)
        mod = mod or structured_mod
        if mod or structured:
            exc = _missing_dependency_error(mod, tb)
            # **谁的脚本缺这个包**：依赖修复要按 (项目, 脚本) 记轮次、按脚本
            # 所在目录找依赖声明。异常一路抛到 app 层时那边只剩下 exc。
            exc.script_name = self.script_name
            # 当时是谁在渲染（内置 / 受管 / 用户的环境）：诊断包的缺依赖现场要说出来
            exc.python_source = getattr(self, "python_source", "") or ""
            return exc
        if code == figcapture.PREVIEW_POISONED_CODE:
            # 预览产物对读方不可信（还原 / 删除 / 标记三道都落空）：与超时同纪律——杀掉判死，
            # 下一次 `get()` 起新会话；新会话 build 成功之前，本进程读 `out_dir` 一律回「无预览」
            self._dead = True
            figcapture.poison_preview_dir(self.out_dir)
            self._kill_now()
        out = WorkerError(msg, tb, code=code)
        out.script_name = self.script_name
        # v1 信封把 `extra` 平铺进 error 对象（`wireproto`：`err.update(exc.extra)`），
        # legacy 的扁平形状则在响应顶层。
        if isinstance(err, dict):
            out.extra = {
                k: v
                for k, v in err.items()
                if k not in ("code", "retryable", "message", "traceback")
            }
        known = err.get("known") if isinstance(err, dict) else resp.get("known")
        tail = self._log_tail()
        return _offer_missing_input(
            _explain_empty_capture(_attach_script_output(out, tail), self.script_name, known, tail),
            self.script_name,
            getattr(self, "figures_dir", None),
        )

    def request(
        self, obj: dict, timeout: float | None = None, *, input_declaration: dict | None = None
    ) -> dict:
        with hold(self), _ExecutionWatch(self, obj.get("cmd")) as watch:
            if watch.key is not None:
                obj = {**obj, "execution_watch": watch.key}
            return self._request_observed(obj, timeout, watch, input_declaration=input_declaration)

    def _request_observed(
        self,
        obj: dict,
        timeout: float | None,
        watch: _ExecutionWatch,
        *,
        input_declaration: dict | None = None,
    ) -> dict:
        obj = {**obj, **_run_payload(getattr(self, "run", None))}
        if getattr(self, "replica", None):
            obj = self.replica.run_payload(obj)
        if getattr(self, "artifact_source", None) is not None:
            obj = {**obj, "artifact_source": self.artifact_source}
        obj = _input_declaration_payload(self, obj.get("cmd"), obj, expected=input_declaration)
        # None → 取模块常量的**当前**值（默认参数会在 def 时定死，测试改不动）
        timeout = REQUEST_TIMEOUT if timeout is None else timeout
        _note_dispatch(self)
        # 所有命令（build/override/export/render_png/preview_png）都经这里，
        # 是「这个会话真的被用了」覆盖面最全的一个点。
        self._touch()
        env = self._envelope(obj)
        rid = env["request_id"]
        t_req = time.perf_counter()
        with self._request_lock(timeout):
            existing = obj.get("cmd") in {
                "render_existing",
                "export_existing",
                "preview_png_existing",
            }
            if existing:
                _require_existing_execution(self, obj.get("expected_execution_id"))
                dispatch_process, dispatch_generation = self.proc, self.generation
            # 拿到锁的那一刻 = 这条请求真正开始被处理。Python 池没有队列，
            # 「排队」全表现为在这把锁上等——所以它就是 queue_wait 的量法。
            t_lock = time.perf_counter()
            if getattr(self, "task_kind", None):
                timeout = max(0.0, timeout - (t_lock - t_req))
            self._lease_until = 0.0  # 调用方的请求已经到手：租约（`ACQUIRE_LEASE`）完成使命
            if obj.get("cmd") != "shutdown":
                _check_lru_ownership(self)
            # worker 在两次请求之间死掉（被杀、OOM）是**同一个故障**，不许按时间窗落进不同的分类
            # （QA LONG-03-B1）：拿锁时已看得见它死了、写管道时撞上 BrokenPipe、写进去之后读到 EOF，
            # 三处都走同一条 `session_dead`（带退出状态与 worker.log 指引）。
            line = ""
            exit_info = None
            try:
                alive = self.alive()
                if alive:
                    watch.sent_ns = time.monotonic_ns()
                    # Once writing starts, an exception cannot prove that no
                    # complete line reached the child (including flush errors).
                    watch.sent = True
                    self._send_request(env, timeout)
            except (OSError, ValueError):  # BrokenPipeError / 管道已关（ValueError: closed file）
                alive = False
            if alive:
                # build 跑的是用户整个脚本 → 静默看门狗；热态操作走平坦上限。
                is_build = obj.get("cmd") == "build"
                line = self._readline(
                    (
                        max(0.0, timeout - (time.perf_counter() - t_lock))
                        if getattr(self, "task_kind", None)
                        else timeout
                    ),
                    idle=BUILD_IDLE_TIMEOUT if is_build else None,
                )
            if not line:
                # **判死要在锁内、且是同步的。**
                #
                # 管道 EOF 就是「这个 worker 没了」的判定。第一版只在锁**外**
                # 调 `self.proc.kill()`——两个问题：① 锁一放，别的线程就能挤进
                # `get()`；② `kill()` 只发信号、**不等进程退出**，紧接着的
                # `poll()` 完全可能还回 None。两条合起来，那条已经判死的 worker
                # 会被当成可用的复用掉，下一次请求写进死管道、等满整个超时——
                # 正是这一支本该消除的竞态。
                #
                # 这里**故意只 kill 不 wait**：现在还持着 `self.lock`，等一个
                # 不肯死的子进程就是把整条会话冻在锁里。收尸交给关停路径
                # （`_terminate_and_reap()`）——`shutdown()` / `force_kill()`
                # 都会走到它，那里才是「等到进程真的没了」的地方。
                # 别照着这一句去写别处的 kill：除了这个持锁窗口，
                # **kill 之后必须 wait**。
                self._dead = True
                # 先问它自己怎么死的（有界：`EXIT_GRACE` 秒），没退再 kill——
                # 与 workerd 的 `reap_after_eof` 同一条顺序。退出码是分辨
                # 「脚本 sys.exit」「Python 致命错误」「access violation」的唯一凭据，
                # EOF 那一刻直接 kill 会把它盖成 TerminateProcess 的那一个。
                exit_info = exit_report(self.proc)
            if existing and line:
                _require_existing_execution(self, obj.get("expected_execution_id"))
                if self.proc is not dispatch_process or self.generation != dispatch_generation:
                    raise WorkerError(
                        "The dispatch instance changed.", code="svg_source_unavailable"
                    )
        if not line:
            # （EOF 的判死已在锁内完成，见上。）
            #
            # workerd 那侧是同一个坑，同一天修的（`session.rs` 的 EOF 分支就地
            # 摘掉进程）。**两条控制面必须给出同一个答案**——pool 是 workerd 的
            # 参考实现，判据分叉就等于有两套语义：文案由 `session_dead_message`
            # 一处产出，退出码的解释表也只有 `describe_exit` 一份。
            tail = self._log_tail(FATAL_TAIL_LINES)
            # worker 在装引擎模块时就退出了（安装副本缺自家文件，#961）：来不及发错误信封，只有日志尾部
            # 留着 traceback。与 workerd 路径（`_to_worker_error` → `_worker_error`）同一个分类入口
            engine_mod = missing_engine_module(tail)
            if engine_mod:
                err = _engine_files_incomplete_error(engine_mod, tail)
            else:
                err = WorkerError(
                    session_dead_message(exit_info, tail, self.log_path), tail, code="session_dead"
                )
            err.extra = {"exit": exit_info} if exit_info is not None else {}
            if obj.get("cmd") != "shutdown":
                # 起在这条解释器上的会话死了：它的体检结论不再担保（ENV-04-B1，见
                # `forget_python_verdict`）。shutdown 之后读到 EOF 是预期现象（worker 不回信封），
                # 不是死——关停不许把刚验过的结论丢掉。
                forget_python_verdict(getattr(self, "python", None))
            raise err
        resp = self._parse_line(line)
        self._check_envelope(resp, rid)
        watch.acknowledge(resp)
        watch.acknowledge(resp.get("error"))
        if resp.get("hash_mismatch"):
            # 不影响本次结果（worker 照常执行了），但两侧的规范化实现已经分叉
            LOG.warning(
                "worker 报告 patch 哈希不一致: %s → %s（%s）",
                env.get("canonical_patch_hash"),
                resp.get("worker_patch_hash"),
                self.script_name,
            )
        if not resp.get("ok"):
            raise _keep_save_raised(self._error_of(resp), resp.get("error"))
        if existing:
            _check_existing_reply(self, obj.get("expected_execution_id"), resp)
        _accept_captured_inputs(self, resp)
        return _merge_timings(
            resp, (t_lock - t_req) * 1000.0, (time.perf_counter() - t_req) * 1000.0
        )

    def ensure_built(self, *, input_declaration: dict | None = None) -> dict:
        # build 要跑用户整个脚本。传的是**兜底上限**——真正判死的是静默看门狗
        # （ADR 0050），所以这里不再需要先知道这个脚本有多慢。
        _begin_settling(self)
        try:
            # 脚本里的 input()（ADR 0099）：build 期间父进程当它的答题方——两条控制面同一个 context manager
            answered: dict = {}

            def once() -> dict:
                with inputbroker.serving(self, answered):
                    return self.request(
                        {"cmd": "build"}, BUILD_HARD_TIMEOUT, input_declaration=input_declaration
                    )

            resp = _build_in_copy(self, once)
        except inputbroker.TranscriptUnavailable as exc:
            self.build_failed = True
            _clear_captured_inputs(self)
            self.last_build_source_sha256 = None
            self.last_build_redirected_write_attempts = None
            self.last_build_locked_writes = None
            self.last_build_sandbox_files = None
            self.last_build_inputs_read = None
            raise WorkerError(str(exc), code=exc.code) from exc
        except BaseException:
            _clear_captured_inputs(self)
            self.build_failed = True
            if (
                getattr(self, "replica", None) and self.alive()
            ):  # 脚本自己报错、进程还在：已经写完了
                settle_replica(self, completed=False, heard=False)
            self.last_build_source_sha256 = None
            self.last_build_redirected_write_attempts = None
            self.last_build_locked_writes = None
            self.last_build_sandbox_files = None
            self.last_build_inputs_read = None
            raise
        self.build_failed = False
        self.built = True
        if (
            getattr(self, "out_dir", None) is not None
        ):  # 只造了一半的 worker（测试替身）没有产物目录
            figcapture.clear_preview_poison(self.out_dir)
        _remember_build_response(self, resp)
        _note_external_modules(self, resp, failed=False)
        try:
            inputbroker.finished(self, self.last_build_script_inputs)  # 执行转录（T08）
        except BaseException:
            # 转录没绑上：这份热结果不能被后续渲染 / 导出复用——回到「没 build」，下次走 ensure_built
            self.built = False
            self.build_failed = True
            _clear_captured_inputs(self)
            self.last_build_descriptors = []
            self.last_build_pdf_pages = []
            self.last_build_source_sha256 = None
            self.last_build_redirected_write_attempts = None
            self.last_build_locked_writes = None
            self.last_build_sandbox_files = None
            self.last_build_inputs_read = None
            raise
        self.last_patch_hash = _EMPTY_PATCH_HASH
        self.last_patch_hash_by_stem.clear()  # 每个 stem 都回到脚本原样
        settle_replica(self, completed=True)
        return resp

    def override(
        self,
        stem: str,
        patches: list,
        preview_dpi: int | None = None,
        inline_svg: bool = False,
        *,
        expected_execution_id: str | None = None,
    ) -> dict:
        if expected_execution_id is not None:
            _require_existing_execution(self, expected_execution_id)
            build = None
        else:
            build = self.ensure_built().get("timings") if not self.built else None
        payload = {"cmd": "override", "stem": stem, "patches": patches}
        if expected_execution_id is not None:
            payload.update(cmd="render_existing", expected_execution_id=expected_execution_id)
        # 不给就**一个字段都不加**：信封形状对既有调用方一字不变
        if preview_dpi:
            payload["preview_dpi"] = int(preview_dpi)
        if inline_svg:
            payload["inline_svg"] = True
        resp = self.request(payload, REQUEST_TIMEOUT)
        self.rev += 1
        self.last_patch_hash = patchspec.patch_hash(patches)
        self.last_patch_hash_by_stem[stem] = self.last_patch_hash
        return _fold_build_timings(resp, build)

    def export(
        self,
        stem: str,
        patches: list,
        path: str,
        fmt: str = "pdf",
        dpi: int = 600,
        *,
        expected_execution_id: str | None = None,
        svg_path: str | None = None,
        require_built: bool = False,
        snapshot_only: bool = False,
        svg_fonttype: str | None = None,
        svg_text_path: str | None = None,
        data_points: list | None = None,
        transparent: bool = False,
        saved_background_from: str | None = None,
    ) -> dict:
        if expected_execution_id is not None:
            _require_existing_execution(self, expected_execution_id)
            build = None
        else:
            if (
                require_built or snapshot_only or saved_background_from is not None
            ) and not self.built:
                raise WorkerError(
                    "An already built Figure session is required for SVG capture.",
                    code="svg_source_unavailable",
                )
            build = self.ensure_built().get("timings") if not self.built else None
        resp = self.request(
            {
                "cmd": "export_existing" if expected_execution_id is not None else "export",
                "stem": stem,
                "patches": patches,
                **(
                    {"expected_execution_id": expected_execution_id}
                    if expected_execution_id is not None
                    else {}
                ),
                "path": path,
                "format": fmt,
                "dpi": dpi,
                **({"svg_path": svg_path} if svg_path is not None else {}),
                **({"require_built": True} if require_built else {}),
                **({"snapshot_only": True} if snapshot_only else {}),
                **({"svg_fonttype": svg_fonttype} if svg_fonttype is not None else {}),
                **({"svg_text_path": svg_text_path} if svg_text_path is not None else {}),
                # QA 1207 P1-5：位图用的透明中间 PDF；不传就一个字节不多
                **({"transparent": True} if transparent else {}),
                **(
                    {"saved_background_from": saved_background_from}
                    if saved_background_from is not None
                    else {}
                ),
                # ADR 0208 §二：数据点 → 这次导出绘制里的位置；不传就一个字节不多
                **({"data_points": data_points} if data_points is not None else {}),
            },
            EXPORT_TIMEOUT,
        )
        return _fold_build_timings(resp, build)

    def svg_path(self, stem: str) -> Path:
        return Path(figcapture.usable_preview_path(self.out_dir, stem, ".svg"))

    def render_png(self, stem: str, width_px: int) -> Path:
        if not self.built:
            self.ensure_built()
        resp = self.request({"cmd": "render_png", "stem": stem, "width": width_px}, REQUEST_TIMEOUT)
        return Path(resp["path"])

    def preview_png(
        self,
        stem: str,
        patches: list,
        width_px: int,
        tag: str,
        *,
        expected_execution_id: str | None = None,
    ) -> Path:
        if expected_execution_id is not None:
            _require_existing_execution(self, expected_execution_id)
        elif not self.built:
            self.ensure_built()
        resp = self.request(
            {
                "cmd": "preview_png_existing"
                if expected_execution_id is not None
                else "preview_png",
                "stem": stem,
                "patches": patches,
                **(
                    {"expected_execution_id": expected_execution_id}
                    if expected_execution_id is not None
                    else {}
                ),
                "width": width_px,
                "tag": tag,
            },
            REQUEST_TIMEOUT,
        )
        return Path(resp["path"])

    def preview_png_snapshot(
        self, stem: str, patches: list, width_px: int, *, expected_execution_id: str | None = None
    ) -> dict:
        """PNG pixels and geometry from the same draw, without a mutable file handoff."""
        if expected_execution_id is not None:
            _require_existing_execution(self, expected_execution_id)
        elif not self.built:
            self.ensure_built()
        return self.request(
            {
                "cmd": "preview_png_existing"
                if expected_execution_id is not None
                else "preview_png",
                "stem": stem,
                "patches": patches,
                **(
                    {"expected_execution_id": expected_execution_id}
                    if expected_execution_id is not None
                    else {}
                ),
                "width": width_px,
                "with_manifest": True,
            },
            REQUEST_TIMEOUT,
        )

    def _wait_until_exited(self, timeout: float) -> bool:
        """有界地等子进程真正退出（被 reap）；返回它现在是否已经退出。

        `poll()` 与 `kill()` 都答不了这个问题：前者只是问一次，后者只是发出
        终止请求。**只有 `wait()` 回来了，进程才真的没了、它的文件句柄才真的
        还给了系统**——Windows 上这正是 `_replay-…` 目录删得掉与删不掉的分界。

        上限是硬的：退出流程不许被一个不肯死的子进程无限挂住。
        """
        try:
            self.proc.wait(timeout=timeout)
            return True
        except subprocess.TimeoutExpired:
            return False
        except (OSError, ValueError):
            # 进程对象已经不可用（多半是被别的线程收过了）——当它已经退出
            return True

    def _close_handles(self) -> None:
        """关掉**父进程**手里的 stdin / stdout / log 句柄（幂等，绝不抛）。

        必须排在 reap 之后：子进程那份句柄要等它真的退出才由内核还回来
        （worker 的 stderr 就直接绑在 `self._log` 上，它继承了 worker.log）。
        少关任何一个，Windows 上那棵目录都删不掉。
        """
        for fh in (
            getattr(self.proc, "stdin", None),
            getattr(self.proc, "stdout", None),
            getattr(self.proc, "stderr", None),
            self._log,
        ):
            if fh is None:
                continue
            try:
                fh.close()
            except (OSError, ValueError):  # 已经关过 / 管道早断了
                pass

    def _terminate_and_reap(self, *, graceful: bool) -> bool:
        """把这条会话关到底，并**确认进程已经消失**，最后关掉父进程的句柄。

        无论从哪条路径进来，结局都一样：

            发 shutdown（可选）→ 等自然退出 → 超时就 kill → **再等一次**
            → 关 stdin/stdout/log

        幂等且绝不抛：进程早退了、管道早断了、已经收过一次，都照常走完。
        全程**不碰模块级 `_lock`**——等子进程退出时把全局锁攥在手里，
        等于让一个卡住的脚本冻结整个池。
        """
        if graceful and self.alive():
            try:
                self.request({"cmd": "shutdown"}, SHUTDOWN_TIMEOUT)
            except (WorkerError, OSError, ValueError):
                # worker 收到 shutdown 就 `raise SystemExit(0)`，协议上**不回**
                # 普通成功信封：父进程在这里读到 EOF 是预期现象，不是故障。
                # （`request()` 的 EOF 分支只 kill 不 wait，收尸由下面这段负责。）
                pass
        # 判死排在等待之前：关停中的会话绝不许被 `get()` 捡回去复用。
        self._dead = True
        if not self._wait_until_exited(SHUTDOWN_TIMEOUT if graceful else 0.0):
            try:
                self.proc.kill()
            except (OSError, ValueError):
                pass
            if not self._wait_until_exited(_REAP_TIMEOUT):
                # 到这一步只剩「内核也收不掉」这一种可能（Windows 上多半是
                # 挂在某个不可中断的内核调用里）。不许静默：这条日志是后面
                # 目录删不掉时唯一能对上号的线索。
                LOG.warning(
                    "worker 进程 kill 后 %.0fs 内仍未退出（pid=%s）: %s",
                    _REAP_TIMEOUT,
                    getattr(self.proc, "pid", "?"),
                    self.script_name,
                )
        confirmed = self.proc.poll() is not None
        self._fenced = not confirmed
        if confirmed:
            self._close_handles()
            release_replica(self)
        return confirmed

    def shutdown(self) -> bool:
        """优雅关停，并**确认进程已被回收、句柄已经关掉**（幂等，绝不抛）。

        老写法只做到 `kill()` 就返回。`kill()` ≠「进程已经退出并释放了文件」：
        正常路径上连 `kill()` 都走不到——shutdown 命令导致的 EOF 让
        `request()` 先把 `_dead` 置上，`finally` 里的 `if self.alive()` 于是
        恒假。整条路径一次 `proc.wait()` 都没有，Windows 上后脚的
        `rmtree` 必然撞 sharing violation（run 32937999297）。
        """
        self._retirement_requested = True
        confirmed = self._terminate_and_reap(graceful=True)
        _stopped_execution(self)
        return confirmed

    def force_kill(self) -> bool:
        """兜底硬杀（`shutdown_all(wait=True)` 在优雅关停超时后调）——**同样等到收尸**。

        只发 kill 不 reap 会让 `wait=True` 名不副实：函数返回了，用户机器上
        python.exe 还在，Popen 没回收，句柄还占着目录。
        """
        self._retirement_requested = True
        confirmed = self._terminate_and_reap(graceful=False)
        _stopped_execution(self)
        return confirmed

    def chart_request(self, payload: dict, timeout: float) -> dict:
        if self.task_kind != "chart":
            raise WorkerError("Chart request needs a fixed task session", code="bad_request")
        return self.request({**payload, "cmd": "chart"}, timeout)


# ============================================================================
# Rust supervisor 路由（tavotto-workerd，契约见 docs/adr/0004-workerd-supervisor.md）
#
# 找得到二进制就把**生命周期**交给它（队列合并、超时强杀、取消、代序隔离），
# 找不到 / 显式禁用就原路走上面那套 Python 实现——那条路径**一行都没动**，
# 它同时还是 workerd 行为的参考实现（reference oracle）。
#
# 分工不许含糊：**Rust 是机制层，Python 是策略层**。解释器优先级
# （`_prioritized_candidates()`）、内置 runtime 的 env/args、超时档位、会话上限，
# 全部在这里算完再装进 spawn 规格交过去。把它们搬进 Rust 就是制造第二个权威。
# ============================================================================

#: 握手（v1 ping）期限：解释器冷启动 + import matplotlib 在慢盘上真能到十几秒。
HANDSHAKE_TIMEOUT = 60.0

#: 单会话队列上限（workerd 的有界队列）。排队无上限时一次卡顿会攒出几百条早就
#: 没人要的渲染，之后逐条跑完——用户看到的是「越用越慢」。
MAX_QUEUE = 32

#: 这些 code 意味着**这条会话的状态已经不可知**，与 Python 池里「超时/错乱就
#: kill，下一次 get() 原地重建」是同一条纪律：标记死亡 → `alive()` 回 False →
#: `get()` 建新的。
_FATAL_CODES = frozenset(
    {
        "session_dead",
        "spawn_failed",
        "handshake_timeout",
        "protocol_mismatch",
        "worker_timeout",
        BUILD_TIMEOUT_CODE,
        "workerd_dead",
        "workerd_unavailable",
        figcapture.PREVIEW_POISONED_CODE,
    }
)


# A first launch can spend several seconds loading the UI and inspecting
# environments. The blank interpreter may wait for that work, never for user input.
_STARTUP_IMPORT_TTL_MS = 12_000


def _prepare_bundled_imports(client, figures_dir: str, script: str) -> None:
    """Start one blank packaged interpreter. No project, environment decision,
    user interpreter, activation probe or session is passed to the child.
    """
    if (
        not runtime.can_preload_bundled()
        or worker_python_env()
        or config.worker_python()
        or projectenv.remembered_record(figures_dir)
        or _workdir_needs_confirmation(figures_dir, script)
        or max_alive() < 2
    ):
        return
    python = runtime.bundled_python()
    if not python:
        return
    env = worker_env(python, SOURCE_BUNDLED, base={})
    if os.path.lexists(Path(env["MPLCONFIGDIR"]) / "matplotlibrc"):
        return
    client.session_cap = max(client.session_cap or 0, workerd_session_cap())
    prefix = execspec.worker_prefix(python, WORKER_PY, runtime.worker_args(bundled=True))
    client.preload([*prefix, "--wait-argv"], env, ttl_ms=_STARTUP_IMPORT_TTL_MS)


def preload_bundled_worker(figures_dir: str, script: str) -> None:
    """Best effort on explicit single-figure startup only (ADR 0160)."""

    from . import workerd_client

    # Capture this client before starting the thread. A late hint must not
    # create a new singleton after shutdown_all(wait=True) has reset it.
    if not runtime.can_preload_bundled():
        return
    client = workerd_client.client()
    if client is None:
        return

    def start() -> None:
        try:
            _prepare_bundled_imports(client, figures_dir, script)
        except Exception as exc:
            LOG.debug("跳过内置解释器预加载 (%s)", type(exc).__name__)

    try:
        threading.Thread(target=start, name="startup-imports", daemon=True).start()
    except RuntimeError:
        LOG.debug("无法启动预加载线程")


def _spawn_spec(
    script_name: str,
    figures_dir: str,
    entry: str,
    out_dir: Path,
    sandbox: Path,
    log_path: Path,
    python: str,
    source: str,
    extra_env: dict | None = None,
    input_remap=None,
    run=None,
    write_roots=None,
    ignored_paths=None,
    stem_aliases=None,
    task=None,
    replica=None,
) -> dict:
    """交给 workerd 的**完整** spawn 规格。

    与 `EngineWorker.__init__` 严格同源：两条路径的 argv 都由
    `execspec.worker_argv` 独家产出（ADR 0014 §0——2026-08-25 之前这里是
    第二份手拼的命令行，同源只靠人肉），`test_workerd_pool.py` 的对拍用例
    继续钉着「交给 workerd 的 argv == Python 池自己 Popen 的」。
    """
    bundled = source == SOURCE_BUNDLED
    args = runtime.worker_args(bundled=bundled)
    spec = execspec.safe_spec(
        script_name,
        str(figures_dir),
        entry,
        interpreter=python,
        sandbox=str(sandbox),
        env=worker_env(python, source, base={}),
        cwd_mode=execspec.CWD_SANDBOX if task else workdir.mode_for(figures_dir),
        # 会话自己那份（与它的代次同一刻取）；不给才现取——重开会话不许换成另一代的表
        input_remap=inputremap.rules_for(figures_dir) if input_remap is None else list(input_remap),
        write_roots=write_roots,
        # 会话自己那份（与 input_remap 同纪律：重开会话不许换成另一份名单）；不给才现取
        ignored_paths=pathignore.paths_for(figures_dir) if ignored_paths is None else ignored_paths,
        # ADR 0162：会话自己那份别名表（重开会话不许换成另一份）；不给才从注册表现取
        stem_aliases=stem_aliases,
        **execspec.run_kwargs(run),
        task=task,
    )
    # 只给**增量**：workerd 继承的本来就是 Flask 自己的环境，整份传过去没有意义
    env = dict(spec.env or {})
    if extra_env:
        # env 参与 workerd 的 spec 哈希（`SpawnSpec::hash`），所以一个一次性
        # 的 salt 就足以拿到一条**必然独立**的会话，绕开「同规格复用 + 引用计数」。
        env = {**env, **extra_env}
    return {
        "argv": execspec.worker_argv(
            replica.execution_spec(spec) if replica else spec,
            worker_py=WORKER_PY,
            out_dir=out_dir,
            runtime_args=args,
            guard_root=replica.project if replica else None,
        ),
        "env": env,
        "log_path": str(log_path),
        "handshake_timeout_ms": int(HANDSHAKE_TIMEOUT * 1000),
        "label": f"{script_name}::{entry}",
        **({"max_frame_bytes": chartwire.MAX_FRAME_BYTES} if task else {}),
    }


def _keep_save_raised(err: WorkerError, facts) -> WorkerError:
    """错误换成更具体的码时 `extra` 会整个换掉；「存图的错误抛给过脚本」不能跟着丢，`_build_in_copy` 凭它重跑一次。"""
    if isinstance(facts, dict) and facts.get(figcapture.SAVE_RAISED_IN_COPY):
        err.extra = {**(err.extra or {}), figcapture.SAVE_RAISED_IN_COPY: True}
    return err


def _worker_error(
    message: str,
    code: str,
    traceback_text: str,
    extra: dict | None = None,
    *,
    project="",
    python="",
) -> WorkerError:
    """错误三元组 → `WorkerError`，**`missing_dependency` 优先于协议 code**。

    判据与 `EngineWorker._error_of` 一致：脚本 `import rdkit` 而渲染环境没有，
    在 worker 那里只是一个普通 `script_error`，但对用户是完全不同的一件事
    （有可执行出口：换成自己的环境）。前端认的是这个 code，不能因为换了控制面
    就变成一段没人能用的通用错误。
    """
    engine_mod = missing_engine_module(f"{message}\n{traceback_text}")
    if engine_mod:
        return _engine_files_incomplete_error(engine_mod, traceback_text)
    tex = _tex_error(message, traceback_text, extra)
    if tex is not None:
        return tex
    foreign = foreign_abi_error(message, traceback_text, extra, project=project)
    if foreign is not None:
        return foreign
    blocked = os_policy_block_error(message, traceback_text, extra)
    if blocked is not None:
        return blocked
    unreadable = unreadable_folder_error(
        message, traceback_text, extra, project=project, python=python
    )
    if unreadable is not None:
        return unreadable
    image = image_format_error(message, traceback_text, extra)
    if image is not None:
        return image
    mod = missing_module(f"{message}\n{traceback_text}")
    structured, structured_mod = structured_missing_dependency(extra)
    mod = mod or structured_mod
    if mod or structured:
        return _missing_dependency_error(mod, traceback_text)
    err = WorkerError(message, traceback_text, code=code)
    if extra:
        # worker 多带的字段（unknown_stem 的 `known` 之类）留给上层
        err.extra = extra
    return err


def _workerd_close_confirmed(response) -> bool:
    return isinstance(response, dict) and (
        response.get("closed") is True or response.get("known") is False
    )


class WorkerdWorker:
    """`EngineWorker` 的等价物，但生命周期由 tavotto-workerd 管。

    **对 `app.py` 完全同形**：`ensure_built` / `override` / `export` /
    `render_png` / `preview_png` / `svg_path` / `out_dir` / `rev` 的签名与返回
    结构一字不差，切控制面对上层透明。
    """

    #: 与 EngineWorker 同形（ADR 0099）。
    script_input_policy = None
    last_build_script_inputs: list = []
    #: 最近一次成功 build **实际读到并执行**的脚本字节的 sha256（worker 自报，build 响应的 `source_sha256`）；
    #: 没 build / build 失败 / 老 worker 没带 = None。TAF 改图验证比的是它，不是 spawn 时采样的 `script_sha1`。
    last_build_source_sha256: str | None = None
    last_captured_inputs: dict | None = None
    last_captured_build: dict | None = None
    last_captured_input_archive: dict | None = None
    last_input_declaration_issue: str | None = None
    last_input_facts: dict | None = None
    #: 最近一次 build 响应里沙盒落空的探路调用（#1254）：build 成功但图可能是空的时，渲染 / 试运行据此挂 `workdir_hint`
    last_build_probe_misses: list | None = None
    last_input_transcript: dict | None = None

    def __init__(
        self,
        script_name: str,
        figures_dir: str,
        entry: str,
        client=None,
        base_dir: Path | None = None,
        extra_env: dict | None = None,
        artifact_source=None,
        run=None,
        pinned: EnvironmentDecision | None = None,
        write_roots=None,
        task=None,
    ):
        from . import workerd_client

        self.task_kind = task
        self.script_name = script_name
        self.figures_dir = figures_dir
        self.entry = entry
        self.artifact_source = figcapture.selected_artifact_context(artifact_source)
        self.run = run  # 与 EngineWorker 同源（T03）
        self.write_roots = None if write_roots is None else tuple(write_roots)  # 同源（#898）
        self.execution_replaces_current = base_dir is None
        self.artifact_admission_lock = threading.Lock()
        # 目录布局与 EngineWorker 完全一致：prune_engine_cache 按 base 走，
        # 换个控制面就换个落点的话，清理会把正在用的会话目录当成垃圾删掉。
        base = base_dir or _worker_base(
            figures_dir,
            script_name,
            self.artifact_source,
            run,
            self.write_roots,
            **({"task": task} if task else {}),
        )
        self.base = base
        self._extra_env = dict(extra_env or {})
        self.out_dir = base / "out"
        self.sandbox = base / "sandbox"
        self.export_dir = base / "export"
        self.log_path = base / "worker.log"
        self._log_offset = 0
        base.mkdir(parents=True, exist_ok=True)
        self._touched = 0.0
        self._touch()
        self.rev = 0
        #: 起会话这一刻：之后动过的输入，不能当成这条会话装着的那份（`rendermemo.take_stamp`）
        self.spawned_ns = time.time_ns()
        self.generation = _next_generation(
            _worker_key(
                figures_dir,
                script_name,
                self.artifact_source,
                run,
                **_roots_kw(self.write_roots),
                **({"task": task} if task else {}),
            )
        )
        # 与 EngineWorker 同源：spawn 时的脚本指纹 + 最后应用的 patch 哈希
        with _seg("fingerprint_ms"):
            self.script_sha1 = "" if task else script_sha1(figures_dir, script_name)
        self.last_patch_hash = ""
        self.last_patch_hash_by_stem: dict[str, str] = {}
        # workerd 自己排队，这把锁只是为了与 EngineWorker 同形（调用方不该关心
        # 是哪条路径）。**绝不拿它包住一次请求**——那会把 workerd 好不容易解开的
        # 「一个慢请求占死整条会话」重新绑回来。
        self.lock = threading.Lock()
        self.progress = ProgressListeners()
        self.built = False
        _execution_state(self)
        self.build_failed = False  # 与 EngineWorker 同一个判据
        self.last_build_descriptors: list = []
        #: 本次 build 里写进 `PdfPages` 的摘要（`figcapture.PdfPagesLedger.summary`；写回守卫用，#1370）
        self.last_build_pdf_pages: list = []
        self.last_build_runtime: dict | None = None
        self.last_build_redirected_write_attempts: list[str] | None = None
        self.last_build_locked_writes: list[str] | None = None
        self.last_build_sandbox_files: dict | None = None
        self.last_build_inputs_read: dict | None = None
        self.last_build_execution_id: str | None = None
        self.child_pid: int | None = None
        self.last_used = time.time()
        self._dead = False
        self._fenced = False  # 强制关闭未确认（见 force_kill）：池里保留、acquire 不得复用
        self._closing = False  # 另一线程正在强制关闭它（`force_cancel` 在池锁内置、关完清）：acquire 不得阻塞等它
        self._client = client or workerd_client.client()
        if self._client is not None:
            # workerd 的会话上限只做兜底、不得比池紧（ADR 0159）：在这条客户端发第一条请求（hello）之前写进去
            self._client.session_cap = max(
                getattr(self._client, "session_cap", 0) or 0, workerd_session_cap()
            )
        if self._client is None:
            raise WorkerdUnavailable("workerd 不可用")
        # 与 EngineWorker 同源：项目级解释器决策的唯一出处是
        # `resolve_worker_python`，换控制面不换答案。
        with _seg("resolve_python_ms"):
            python, self.python_source = _resolve_for_worker(
                figures_dir, None if task else script_name, pinned
            )
        self.python = python
        self.launcher = None
        if launcher_mod.launcher_for_interpreter(python) is not None:
            # workerd 的 spawn 规格里没有激活增量：需要 Conda 激活的解释器只走 Python 池（调用方回退）
            raise WorkerdUnavailable("该解释器需要 Conda 激活启动，workerd 不接")
        if _overlay_for(figures_dir, python, pinned):
            # 同理：叠加环境（ROOT）不进 workerd 的 spawn 规格（规格进回执与哈希，不带安装路径），只走 Python 池
            raise WorkerdUnavailable("该解释器需要叠加 ROOT 环境启动，workerd 不接")
        if not task and runenv.key(figures_dir):
            # 项目的运行环境变量（ADR 0221 修订 §九-2）同理不进 workerd 的 spawn 规格：只走 Python 池（调用方回退）
            raise WorkerdUnavailable("该项目设了运行环境变量，workerd 不接")
        with _seg("env_probe_ms"):
            self.python_generation = projectenv.environment_generation(python)
            self.env_state = launcher_mod.env_state_of(python)
            self.launch_context = launcher_mod.context_key(python)
        # 与 EngineWorker 同源：改指表的代次与规则同一刻取（ADR 0106 §五）
        with _seg("fingerprint_ms"):
            self.remap_generation, remap_rules = (
                (None, []) if task else inputremap.snapshot(figures_dir)
            )
        # 与 EngineWorker 同形：两条控制面都持一份 ExecutionSpec（唯一权威
        # 构造函数 `execspec.safe_spec`；argv 由 `_spec()` → `_spawn_spec`
        # 按同一份 spec 语义产出）。
        self.spec = execspec.safe_spec(
            script_name,
            str(figures_dir),
            entry,
            interpreter=python,
            sandbox=str(self.sandbox),
            env=worker_env(python, self.python_source, base={}),
            # 与 `_spawn_spec()` 同一个出处：这份属性是 ExecutionReceipt 的
            # LaunchContext 来源（ADR 0053），漏了 cwd_mode 就会在 project 模式下
            # 把「脚本目录」报成「沙盒」——而真正 spawn 的 argv 早就带着 `--cwd`。
            cwd_mode=execspec.CWD_SANDBOX if task else workdir.mode_for(figures_dir),
            # ADR 0106：用户指认过的只读改指表，三条 spawn 路径同一个出处（与代次同一刻取）
            input_remap=remap_rules,
            write_roots=self.write_roots,
            ignored_paths=() if task else pathignore.paths_for(figures_dir),
            task=task,
            **execspec.run_kwargs(run),
        )
        if task is not None:
            try:
                self._client.ensure_started()
            except workerd_client.WorkerdError as exc:
                raise WorkerdUnavailable(str(exc)) from exc
            if "bounded_chart_tasks" not in self._client.hello.get("capabilities", []):
                raise WorkerdUnavailable("workerd does not support bounded chart tasks")
        self._session_id = ""
        _open_replica(self)
        try:
            self._open()
        except BaseException:
            discard_replica(self)
            raise

    # ---------------------------------------------------------------- 会话
    def _spec(self) -> dict:
        return _spawn_spec(
            self.script_name,
            getattr(self, "figures_dir", None),
            self.entry,
            self.out_dir,
            self.sandbox,
            self.log_path,
            self.python,
            self.python_source,
            self._extra_env,
            input_remap=self.spec.input_remap,
            run=self.run,
            write_roots=self.write_roots,
            ignored_paths=self.spec.ignored_paths,
            stem_aliases=self.spec.stem_aliases,
            replica=getattr(self, "replica", None),
            **({"task": self.task_kind} if getattr(self, "task_kind", None) else {}),
        )

    def _open(self) -> None:
        from . import workerd_client

        LOG.info(
            "workerd 会话打开: %s（entry=%s，解释器来源=%s）",
            self.script_name,
            self.entry,
            logsafe.known(self.python_source, SOURCE_LABELS),
        )
        # 这一代从日志的哪个字节开始：workerd 也是 append 到同一个文件
        self._log_offset = start_log_generation(self.log_path)
        try:
            with _seg("handshake_ms"):
                payload = self._spec()
                if (
                    self.python_source == SOURCE_BUNDLED
                    and self.execution_replaces_current
                    and not self._extra_env
                    and not getattr(self, "task_kind", None)
                    and current_purpose() == PURPOSE_FOREGROUND
                    and "preload_once" in getattr(self._client, "hello", {}).get("capabilities", [])
                ):
                    payload["accept_preload"] = True
                started = time.perf_counter()
                resp = self._client.call("open_session", payload=payload, timeout=HANDSHAKE_TIMEOUT)
                cur = getattr(_TRACE, "cur", None)
                if cur is not None and resp.get("preloaded") is True:
                    cur["preloaded_handshake_ms"] = (time.perf_counter() - started) * 1000
        except workerd_client.WorkerdError as exc:
            self._dead = True
            # **失败也要认领 session_id 并把它关掉。**
            # workerd 在 open 的那一刻就把会话记进了 sessions / by_hash，
            # 握手或 spawn 失败时那条记录不会自己消失；而失败响应里的
            # session_id 是唯一的线索，不认领的话它就成了谁也够不着的幽灵：
            # refs 停在 1，只能等超出 max_sessions 时被淘汰——被挤掉的往往是
            # **真正在用**的那条会话。
            # 关不掉就算了（workerd 可能已经整个没了），绝不让清理动作把
            # 真正的失败原因盖过去。
            if exc.session_id:
                try:
                    self._client.call(
                        "close_session",
                        session_id=exc.session_id,
                        payload={"force": True},
                        timeout=5.0,
                    )
                except workerd_client.WorkerdError:
                    LOG.debug("open 失败后清理会话 %s 也没成功", exc.session_id)
            raise self._to_worker_error(exc) from exc
        self._session_id = resp.get("session_id", "")
        # workerd 起的那个 Python 子进程的 pid（回执核「自报来自这一条会话」用，ADR 0070）；
        # 老 workerd 不报就是 None——那一维核不了，如实不核
        pid = resp.get("pid")
        self.child_pid = int(pid) if isinstance(pid, int) and pid > 0 else None
        try:
            _note_replica_child(self)
        except WorkerError:
            self.force_kill()
            raise
        self.built = False
        self.last_build_descriptors = []
        self.last_build_pdf_pages = []

    def _log_tail(self, n: int = 30) -> str:
        # 偏移带默认值：协议用例用 `__new__` 绕过构造器造 worker
        text = _log_tail_from(self.log_path, getattr(self, "_log_offset", 0), n)
        replica = getattr(self, "replica", None)
        return replica.to_project(text) if replica else text

    def _to_worker_error(self, exc, *, is_build: bool = False) -> WorkerError:
        code = exc.code or ""
        if replica := getattr(self, "replica", None):
            exc.args = tuple(replica.map_back(list(exc.args)))
            exc.traceback_text = replica.to_project(exc.traceback_text or "")
            exc.extra = replica.map_back(exc.extra)
        if is_build and code == "worker_timeout":
            # 两条控制面同一个答案：workerd 只知道「超时」，是不是 build 只有
            # 这边知道（ADR 0048）。
            code = BUILD_TIMEOUT_CODE
        if code in _FATAL_CODES or (
            code == "svg_resource_limit" and getattr(self, "task_kind", None)
        ):
            # 状态未知的会话绝不复用（与 Python 池的超时/错乱路径同纪律）
            self._dead = True
        if code == figcapture.PREVIEW_POISONED_CODE:
            figcapture.poison_preview_dir(self.out_dir)  # 读方进程：新会话 build 成功前回「无预览」
        tb = exc.traceback_text or ""
        if not tb and code in _FATAL_CODES:
            tb = self._log_tail(FATAL_TAIL_LINES)  # 进程级失败时 worker 的 traceback 全在日志里
        message = str(exc)
        _note_external_modules(self, exc.extra, failed=True)
        if code == "session_dead":
            forget_python_verdict(getattr(self, "python", None))
        if code == "session_dead" and isinstance(exc.extra, dict) and "exit" in exc.extra:
            # workerd 只如实报退出状态（`ExitReport`），怎么解释、日志空不空要不要
            # 说，都归这边——与 Python 池的 EOF 路径同一句话（`session_dead_message`）。
            message = session_dead_message(exc.extra.get("exit"), tb, self.log_path)
        err = _keep_save_raised(
            _worker_error(
                message,
                code,
                tb,
                exc.extra,
                project=getattr(self, "figures_dir", ""),
                python=getattr(self, "python", ""),
            ),
            exc.extra,
        )
        # 两条控制面在「缺包时上层拿得到哪些事实」上必须给同一个答案
        err.script_name = self.script_name
        err.python_source = getattr(self, "python_source", "") or ""
        # ……「脚本跑完没出图」「脚本要命令行参数」也是同一条纪律：workerd 把
        # `known` 透传在 extra 里，argparse 的 usage 在 worker.log 里
        tail = self._log_tail()
        return _offer_missing_input(
            _explain_empty_capture(
                _attach_script_output(err, tail),
                self.script_name,
                (exc.extra or {}).get("known"),
                tail,
            ),
            self.script_name,
            getattr(self, "figures_dir", None),
        )

    def _call(
        self,
        op: str,
        timeout: float,
        *,
        stem: str | None = None,
        payload: dict | None = None,
        idle_timeout: float | None = None,
        input_declaration: dict | None = None,
    ) -> dict:
        with hold(self):
            # The supervisor serializes RPCs. Enter hold before checking the
            # eviction flag, including when undoing a managed installation.
            self._lease_until = 0.0
            _check_lru_ownership(self)
            return self._call_watched(
                op,
                timeout,
                stem=stem,
                payload=payload,
                idle_timeout=idle_timeout,
                input_declaration=input_declaration,
            )

    def _call_watched(
        self,
        op: str,
        timeout: float,
        *,
        stem: str | None = None,
        payload: dict | None = None,
        idle_timeout: float | None = None,
        input_declaration: dict | None = None,
    ) -> dict:
        with _ExecutionWatch(self, op) as watch:
            if watch.key is not None:
                payload = {**(payload or {}), "execution_watch": watch.key}
            return self._call_observed(
                op,
                timeout,
                stem=stem,
                payload=payload,
                idle_timeout=idle_timeout,
                watch=watch,
                input_declaration=input_declaration,
            )

    def _call_observed(
        self,
        op,
        timeout,
        *,
        stem,
        payload,
        idle_timeout,
        watch: _ExecutionWatch,
        input_declaration: dict | None = None,
    ) -> dict:
        from . import workerd_client

        payload = {**(payload or {}), **_run_payload(getattr(self, "run", None))}
        if getattr(self, "artifact_source", None) is not None:
            payload = {**(payload or {}), "artifact_source": self.artifact_source}
        payload = _input_declaration_payload(self, op, payload, expected=input_declaration)
        _note_dispatch(self)
        self._touch()
        t_req = time.perf_counter()
        existing = op in {"render_existing", "export_existing", "preview_png_existing"}
        if existing:
            _require_existing_execution(self, payload.get("expected_execution_id"))
            dispatch_session = self._session_id
        for attempt in (0, 1):
            t_call = time.perf_counter()
            try:
                watch.sent = True
                watch.sent_ns = time.monotonic_ns()
                resp = self._client.call(
                    op,
                    session_id=dispatch_session if existing else self._session_id,
                    stem=stem,
                    # 每次发送才换：重开会话后副本是新的一份
                    payload=self.replica.run_payload(payload)
                    if getattr(self, "replica", None)
                    else payload or {},
                    timeout=timeout,
                    idle_timeout=idle_timeout,
                )
            except workerd_client.WorkerdError as exc:
                watch.acknowledge(exc.extra)
                if exc.extra.get("request_sent") is False:
                    watch.sent = False
                if exc.code == "unknown_session":
                    # This attempt did not reach a child. A failed reopen is not
                    # an ambiguous user-code execution either.
                    watch.sent = False
                if exc.code == "unknown_session" and (
                    existing or payload.get("require_built") or payload.get("snapshot_only")
                ):
                    self._dead = True
                    raise WorkerError(
                        "The existing Figure session expired; SVG capture cannot rerun it.",
                        code="svg_source_unavailable",
                    ) from exc
                # workerd 重启过 → session_id 作废。这条**透明重开一次**：
                # 对上层来说这只是一次稍慢的渲染，没有任何语义变化。
                if exc.code == "unknown_session" and self.artifact_source is not None:
                    # A new child has no parent-validated selected baseline. Never
                    # transparently apply edits before admission runs again.
                    self._dead = True
                    error = WorkerError(
                        "The selected source session expired; reopen it.",
                        code="artifact_source_unavailable",
                    )
                    error.extra = {"reason": "source_changed", "retryable": True}
                    raise error from exc
                # 会话是被**我们自己**强制关掉的（取消）：在飞的调用先于 close_session 的回应收到 unknown_session——
                # 这不是 workerd 重启，不许透明重开（重开 = 把刚取消的脚本再跑一遍；Windows 打包产物上实测撞到）
                if exc.code == "unknown_session" and getattr(self, "_force_closing", False):
                    raise self._to_worker_error(exc, is_build=op == "build") from exc
                if exc.code == "unknown_session" and op == "chart":
                    # chartprocess owns the single retry and its deadline, even
                    # if an earlier attempt ended in a different failure mode.
                    self._dead = True
                    raise self._to_worker_error(exc) from exc
                if exc.code == "unknown_session" and attempt == 0:
                    LOG.warning("workerd 会话已失效，重开: %s", self.script_name)
                    used = getattr(self, "replica", None)
                    discard_replica(self)  # 旧进程用过的那份不能接着用
                    _open_replica(self)
                    if used is not None and "input_declaration" in payload:
                        declared = used.map_back(payload["input_declaration"])
                        if self.replica is not None:
                            declared = self.replica.input_declaration(declared)
                        payload = {**payload, "input_declaration": declared}
                    self._open()
                    if getattr(self, "_force_closing", False):
                        # 重开进行中被取消：`force_kill()` 当时只看得见旧的 session_id。刚开好的这条
                        # 当场关掉，请求不再发（发了 = 把刚取消的脚本又跑一遍）
                        self.force_kill()
                        raise self._to_worker_error(exc, is_build=op == "build") from exc
                    continue
                raise self._to_worker_error(exc, is_build=op == "build") from exc
            watch.acknowledge(resp)
            if getattr(self, "replica", None):
                resp = self.replica.map_back(resp)
            if existing:
                if (
                    self._session_id != dispatch_session
                    or resp.get("session_id") != dispatch_session
                ):
                    raise WorkerError(
                        "The dispatch session changed.", code="svg_source_unavailable"
                    )
                _check_existing_reply(self, payload.get("expected_execution_id"), resp)
            _accept_captured_inputs(self, resp)
            if resp.get("hash_mismatch"):
                # 本次结果照常可用（worker 执行了），但两侧的规范化实现已经分叉
                LOG.warning(
                    "worker 报告 patch 哈希不一致: %s → %s（%s）",
                    resp.get("canonical_patch_hash"),
                    resp.get("worker_patch_hash"),
                    self.script_name,
                )
            # 真正的排队发生在 workerd 的合并队列里（Rust 侧），由它在成功响应里自报
            # （进队到出队）。没自报的是旧 workerd：只能给 Python 侧那段（≈0，本进程
            # 不排队），别把它当成「没排队」。口径见 ADR 0004 §6。
            reported = resp.get("queue_wait_ms")
            wait_ms = (
                float(reported)
                if isinstance(reported, (int, float)) and not isinstance(reported, bool)
                else (t_call - t_req) * 1000.0
            )
            return _merge_timings(resp, wait_ms, (time.perf_counter() - t_req) * 1000.0)
        raise WorkerError("workerd 会话重开后仍不可用", self._log_tail(), code="session_dead")

    # ---------------------------------------------------------------- 同 EngineWorker
    def alive(self) -> bool:
        return not self._dead

    def _touch(self) -> None:
        import os

        now = time.time()
        if now - self._touched < _TOUCH_INTERVAL:
            return
        self._touched = now
        try:
            os.utime(self.base, None)
        except OSError:
            pass

    @contextlib.contextmanager
    def _relay_log_growth(self):
        """build 期间把「worker.log 还在长」转成进度事件（#1207）。

        静默看门狗在 workerd 里（Rust 侧 stat），Python 这边只是阻塞在 `client.call`
        里，看不到日志——所以这里**必须**有一条小线程做同一件事（一次 stat / 2 s，与
        Python 池的 `_wait_with_watchdog` 同一个 `_PROGRESS_POLL` 与 `_log_size`）。
        它只发事件，不裁决任何超时；build 一返回就停。
        """
        stop = threading.Event()

        def pump() -> None:
            size = _log_size(self.log_path)
            while not stop.wait(_PROGRESS_POLL):
                grown = _log_size(self.log_path)
                if grown != size:
                    size = grown
                    self.progress.note_growth()

        t = threading.Thread(target=pump, daemon=True, name="mm-workerd-progress")
        t.start()
        try:
            yield
        finally:
            stop.set()
            t.join(_PROGRESS_POLL + 1.0)

    def ensure_built(self, *, input_declaration: dict | None = None) -> dict:
        # 与 Python 池同一条判据（ADR 0050）：兜底上限 + 静默看门狗，
        # 看门狗由 workerd 那侧执行（它 stat 的是同一个 worker.log）。
        _begin_settling(self)
        try:
            answered: dict = {}

            def once() -> dict:
                # 与 EngineWorker 同一个答题方（ADR 0099）
                with inputbroker.serving(self, answered), self._relay_log_growth():
                    return self._call(
                        "build",
                        BUILD_HARD_TIMEOUT,
                        idle_timeout=BUILD_IDLE_TIMEOUT,
                        input_declaration=input_declaration,
                    )

            resp = _build_in_copy(self, once)
        except inputbroker.TranscriptUnavailable as exc:
            self.build_failed = True
            _clear_captured_inputs(self)
            self.last_build_source_sha256 = None
            self.last_build_redirected_write_attempts = None
            self.last_build_locked_writes = None
            self.last_build_sandbox_files = None
            self.last_build_inputs_read = None
            raise WorkerError(str(exc), code=exc.code) from exc
        except BaseException:
            _clear_captured_inputs(self)
            self.build_failed = True  # 与 EngineWorker 同一个判据
            if getattr(self, "replica", None) and self.alive():
                settle_replica(self, completed=False, heard=False)
            self.last_build_source_sha256 = None
            self.last_build_redirected_write_attempts = None
            self.last_build_locked_writes = None
            self.last_build_sandbox_files = None
            self.last_build_inputs_read = None
            raise
        self.build_failed = False
        self.built = True
        if (
            getattr(self, "out_dir", None) is not None
        ):  # 只造了一半的 worker（测试替身）没有产物目录
            figcapture.clear_preview_poison(self.out_dir)
        _remember_build_response(self, resp)
        _note_external_modules(self, resp, failed=False)
        try:
            inputbroker.finished(self, self.last_build_script_inputs)  # 执行转录（T08）
        except BaseException:
            # 转录没绑上：这份热结果不能被后续渲染 / 导出复用——回到「没 build」，下次走 ensure_built
            self.built = False
            self.build_failed = True
            _clear_captured_inputs(self)
            self.last_build_descriptors = []
            self.last_build_pdf_pages = []
            self.last_build_source_sha256 = None
            self.last_build_redirected_write_attempts = None
            self.last_build_locked_writes = None
            self.last_build_sandbox_files = None
            self.last_build_inputs_read = None
            raise
        self.last_patch_hash = _EMPTY_PATCH_HASH
        self.last_patch_hash_by_stem.clear()  # 每个 stem 都回到脚本原样
        settle_replica(self, completed=True)
        return resp

    def override(
        self,
        stem: str,
        patches: list,
        preview_dpi: int | None = None,
        inline_svg: bool = False,
        *,
        expected_execution_id: str | None = None,
    ) -> dict:
        if expected_execution_id is not None:
            _require_existing_execution(self, expected_execution_id)
            build = None
        else:
            build = self.ensure_built().get("timings") if not self.built else None
        payload: dict = {"patches": patches}
        if preview_dpi:
            payload["preview_dpi"] = int(preview_dpi)
        if inline_svg:
            payload["inline_svg"] = True
        op = "render"
        if expected_execution_id is not None:
            op = "render_existing"
            payload["expected_execution_id"] = expected_execution_id
        resp = self._call(op, REQUEST_TIMEOUT, stem=stem, payload=payload)
        self.rev += 1
        self.last_patch_hash = patchspec.patch_hash(patches)
        self.last_patch_hash_by_stem[stem] = self.last_patch_hash
        return _fold_build_timings(resp, build)

    def export(
        self,
        stem: str,
        patches: list,
        path: str,
        fmt: str = "pdf",
        dpi: int = 600,
        *,
        expected_execution_id: str | None = None,
        svg_path: str | None = None,
        require_built: bool = False,
        snapshot_only: bool = False,
        svg_fonttype: str | None = None,
        svg_text_path: str | None = None,
        data_points: list | None = None,
        transparent: bool = False,
        saved_background_from: str | None = None,
    ) -> dict:
        if expected_execution_id is not None:
            _require_existing_execution(self, expected_execution_id)
            build = None
        else:
            if (
                require_built or snapshot_only or saved_background_from is not None
            ) and not self.built:
                raise WorkerError(
                    "An already built Figure session is required for SVG capture.",
                    code="svg_source_unavailable",
                )
            build = self.ensure_built().get("timings") if not self.built else None
        resp = self._call(
            "export_existing" if expected_execution_id is not None else "export",
            EXPORT_TIMEOUT,
            stem=stem,
            payload={
                "patches": patches,
                **(
                    {"expected_execution_id": expected_execution_id}
                    if expected_execution_id is not None
                    else {}
                ),
                "path": path,
                "format": fmt,
                "dpi": dpi,
                **({"svg_path": svg_path} if svg_path is not None else {}),
                **({"require_built": True} if require_built else {}),
                **({"snapshot_only": True} if snapshot_only else {}),
                **({"svg_fonttype": svg_fonttype} if svg_fonttype is not None else {}),
                **({"svg_text_path": svg_text_path} if svg_text_path is not None else {}),
                # QA 1207 P1-5：位图用的透明中间 PDF；不传就一个字节不多
                **({"transparent": True} if transparent else {}),
                **(
                    {"saved_background_from": saved_background_from}
                    if saved_background_from is not None
                    else {}
                ),
                # ADR 0208 §二：数据点 → 这次导出绘制里的位置；不传就一个字节不多
                **({"data_points": data_points} if data_points is not None else {}),
            },
        )
        return _fold_build_timings(resp, build)

    def svg_path(self, stem: str) -> Path:
        return Path(figcapture.usable_preview_path(self.out_dir, stem, ".svg"))

    def render_png(self, stem: str, width_px: int) -> Path:
        if not self.built:
            self.ensure_built()
        resp = self._call("render_png", REQUEST_TIMEOUT, stem=stem, payload={"width": width_px})
        return Path(resp["path"])

    def preview_png(
        self,
        stem: str,
        patches: list,
        width_px: int,
        tag: str,
        *,
        expected_execution_id: str | None = None,
    ) -> Path:
        if expected_execution_id is not None:
            _require_existing_execution(self, expected_execution_id)
        elif not self.built:
            self.ensure_built()
        resp = self._call(
            "preview_png_existing" if expected_execution_id is not None else "preview_png",
            REQUEST_TIMEOUT,
            stem=stem,
            payload={
                "patches": patches,
                **(
                    {"expected_execution_id": expected_execution_id}
                    if expected_execution_id is not None
                    else {}
                ),
                "width": width_px,
                "tag": tag,
            },
        )
        return Path(resp["path"])

    def preview_png_snapshot(
        self, stem: str, patches: list, width_px: int, *, expected_execution_id: str | None = None
    ) -> dict:
        if expected_execution_id is not None:
            _require_existing_execution(self, expected_execution_id)
        elif not self.built:
            self.ensure_built()
        return self._call(
            "preview_png_existing" if expected_execution_id is not None else "preview_png",
            REQUEST_TIMEOUT,
            stem=stem,
            payload={
                "patches": patches,
                **(
                    {"expected_execution_id": expected_execution_id}
                    if expected_execution_id is not None
                    else {}
                ),
                "width": width_px,
                "with_manifest": True,
            },
        )

    def shutdown(self) -> bool:
        """Graceful release; report whether the supervisor actually retired it."""
        from . import workerd_client

        self._retirement_requested = True

        if not self._session_id:
            return True
        try:
            response = self._client.call(
                "close_session", session_id=self._session_id, timeout=SHUTDOWN_TIMEOUT, slack=5.0
            )
            # A released reference can leave the same spawn cached and alive.
            confirmed = _workerd_close_confirmed(response)
            if confirmed:
                release_replica(self)
            return confirmed
        except workerd_client.WorkerdError:
            return False
        finally:
            self._dead = True
            _stopped_execution(self)

    def force_kill(self) -> bool:
        """硬关：workerd 当场杀掉 worker，不等在飞的活跑完。False 表示关停未确认，不能据此重跑。"""
        from . import workerd_client

        if not self._session_id:
            return True
        # 先落标记再发关闭：在飞的 `_call` 可能先于这次回应收到 unknown_session，它据此不重开
        self._retirement_requested = True
        self._force_closing = True
        try:
            response = self._client.call(
                "close_session",
                session_id=self._session_id,
                payload={"force": True},
                timeout=SHUTDOWN_TIMEOUT,
                slack=2.0,
            )
        except workerd_client.WorkerdError:
            # 关停未确认：workerd 那头的会话 / by_hash 可能还在。标「已围栏」——池里保留这个句柄，
            # `acquire()` 不得把它当「已死」丢掉再按同一规格重开（#837），要等重试关闭被确认
            self._fenced = True
            return False
        else:
            # close_session 对已关的会话是幂等成功，重试一次即可确认；只认「确实关了 / 本来就不认识」
            confirmed = _workerd_close_confirmed(response)
            self._fenced = not confirmed
            if confirmed:
                release_replica(self)
            return confirmed
        finally:
            self._dead = True
            _stopped_execution(self)

    def chart_request(self, payload: dict, timeout: float) -> dict:
        if self.task_kind != "chart":
            raise WorkerError("Chart request needs a fixed task session", code="bad_request")
        return self._call("chart", timeout, payload=payload)


class WorkerdUnavailable(RuntimeError):
    """workerd 这条路走不通（没装 / 禁用 / 起不来）——调用方回退 Python 池。"""


def workerd_path() -> str | None:
    """本次进程实际会用的 workerd 可执行文件（禁用或找不到回 None）。"""
    from . import workerd_client

    return workerd_client.find_workerd()


def control_plane() -> dict:
    """当前渲染控制面：**下一条会话会走谁** + 池里活着的会话**实际走的谁**。

    两个字段缺一不可。`_new_worker()` 在 workerd 建会话失败时会**静默回退**到
    Python 池（那是刻意的：加速件起不来不该让渲染整个不可用），所以只报
    `selected` 会把「打进去了但一直没用上」说成一切正常——而那正是「功能全在、
    只是慢」这一类最难被发现的失灵。冒烟脚本与诊断包都据此判定。
    """
    path = workerd_path()
    with _lock:
        sessions = [
            "workerd" if isinstance(w, WorkerdWorker) else "python" for w in _workers.values()
        ]
    return {"selected": "workerd" if path else "python", "path": path, "sessions": sessions}


#: 起会话前的门（除工作目录那道之外的）：`(figures_dir, script_name) -> None`，要拦就抛
#: `WorkerError`。今天只有一份——`deprepair._spawn_gate`（联合依赖准备，U04）；它在
#: `deprepair` import 时登记。放在这里而不是直接 import，是因为 `deprepair` import 本模块。
SPAWN_GATES: list = []


def register_spawn_gate(gate) -> None:
    if gate not in SPAWN_GATES:
        SPAWN_GATES.append(gate)


#: 要起新会话之前「换不换解释器」的决定：`(figures_dir, script_name) -> None`。今天只有一份——
#: `deprepair.decide_environment`（缺包时自动改用装齐的用户环境，ADR 0079 §四），同样在 `deprepair`
#: import 时登记。它与 `SPAWN_GATES` 分开、且排在 `acquire()` 解析解释器与查租约**之前**：门跑在
#: `_new_worker()` 里，那时 `is_mutating` 已经查过了——在门里换解释器，查的是旧的、起的是新的（Codex #522 P1）。
ENVIRONMENT_DECIDERS: list = []
# Project lifecycle owns this optional port; the pool must not import watchers.
# No watcher is registered in standalone pool consumers, so their cold path is
# unchanged. Invocations are outside _lock, and existing hot sessions skip it.
COLD_ACQUIRE_OBSERVER: Callable[[str, str], None] | None = None


def set_cold_acquire_observer(observer: Callable[[str, str], None] | None) -> None:
    global COLD_ACQUIRE_OBSERVER
    COLD_ACQUIRE_OBSERVER = observer


#: 起会话时检测出的解释器与记录已不是同一个（别的脚本在两次解析之间换了共享的项目记录）。
ENVIRONMENT_CHANGED = "environment_changed"

#: 图表画图遇到超时类：同一张图再画一次多半还要等满一遍。
_CHART_TIMEOUTS = frozenset({"worker_timeout", "handshake_timeout", BUILD_TIMEOUT_CODE})
#: 图表画图遇到这些是执行环境坏了或换了（进程或 supervisor 没了、起不来、协议错乱、解释器变了），
#: 换个会话可能就好。取 `_FATAL_CODES` 加 `unknown_session` 与 `ENVIRONMENT_CHANGED`。
#: 其中 build 超时与预览失效在图表请求上走不到（图表会话不 build、不写预览产物），不特意排除。
_CHART_LOST = (_FATAL_CODES | {"unknown_session", ENVIRONMENT_CHANGED}) - _CHART_TIMEOUTS


def chart_execution_fault(error: WorkerError) -> str:
    """``"timeout"`` / ``"lost"``：图表请求因执行环境失败；``""``：这份请求本身画不出来。

    图表通道会把超时改写成自己的码、把恢复失败另起一个错（`chartprocess.run_request`），
    原因链上的那个 `WorkerError` 才是执行环境的码。
    """
    cause = error.__cause__ if isinstance(error.__cause__, WorkerError) else error
    if error.extra.get("chart_error") or cause.extra.get("chart_error"):
        return ""
    if cause.code in _CHART_TIMEOUTS:
        return "timeout"
    return "lost" if cause.code in _CHART_LOST else ""


@dataclass(frozen=True)
class EnvironmentDecision:
    """「换不换解释器」那一次决定的**结果**——不可变值（Codex #820 r4220794171）。

    检测模式的锁只护住检测本身；返回之后消费方（`preparation.plan_for` 的快照、`acquire()` 起会话）若再各自解析
    共享的项目记录，同一项目的另一个脚本就能在两次解析之间把记录换成它的解释器，前一个脚本于是在一个从未为它验证过的
    解释器下执行。所以决定在**锁内**把「此刻生效的解释器 + 来源 + 环境代」一并取下，消费方只认这份值：计划快照
    用它，起会话用它，起出来的会话与它对不上就 `environment_changed`，绝不静默换。

    `python` 为空 = 没有可钉的值（非检测模式 / 解析不出解释器），消费方照旧各自解析。"""

    adopted: dict | None = None
    python: str = ""
    source: str = ""
    generation: str = ""
    #: 钉下那一刻的完整启动上下文（`launcher.context_key`：`direct`，或 Conda 激活 + conda + prefix + 环境版本）。
    #: conda install / 改 activate.d 不换代，conda 从找不到变成找得到（直接启动 → 激活）也不换代——计划验证的都不是那个
    #: 环境（P09）。空 = 没钉（旧值 / 替身），只比路径与代
    launch_context: str = ""
    #: 这一轮检测里**被评估但没选用**的候选各自的落选原因（`userenvs.rejection_reason` 的形状：不透明 id + 来源 + 稳定码，
    #: 不带路径）。没评估（默认链条能跑 / 确认模式 / 非检测模式）= 空。供前端卡片与诊断包读，不参与 `matches`
    rejected: tuple[dict, ...] = ()
    #: 钉下的解释器要带的叠加环境（ROOT，`rootenv.overlay_spec`）；与解释器同一次决定，起会话时只认它。不参与 `matches`
    env_overlay: dict | None = None

    @property
    def pinned(self) -> bool:
        return bool(self.python)

    def matches(self, python: str) -> bool:
        """某条解释器（路径 + 此刻的环境代）还是不是这次决定钉下的那一个。"""
        return (
            self.pinned
            and same_python(python, self.python)
            and (
                not self.generation or projectenv.environment_generation(python) == self.generation
            )
            and (not self.launch_context or launcher_mod.context_key(python) == self.launch_context)
        )

    def matches_worker(self, worker) -> bool:
        """缓存的会话是不是这次决定钉下的那一个：路径与**起会话那一刻的环境代**都要对得上。

        钉下的有环境代而会话没记（空）= 对不上——同一路径的环境可能已被原地重建，复用旧进程会拿旧 / 混合的包出图
        （Codex #820 r4232403630）。钉下的没有环境代 = 只比路径。"""
        if not (self.pinned and same_python(getattr(worker, "python", ""), self.python)):
            return False
        born = getattr(worker, "python_generation", "") or ""
        if (
            self.launch_context
            and (getattr(worker, "launch_context", "") or "") != self.launch_context
        ):
            return False
        return not self.generation or born == self.generation


def generation_stale(worker) -> bool:
    """会话起的时候记下的环境代，与它的解释器**此刻**的环境代不是同一代（环境被原地重建了），或 Conda 环境版本
    / 启动上下文（`launcher.context_key`：直接启动 ↔ 激活、环境版本）变了。会话没记的（替身 / 路径不存在）不判陈旧。"""
    python = getattr(worker, "python", "")
    # Conda 环境原地变了（conda install / 改 activate.d / env config vars）：`environment_generation` 故意不看包与钩子，
    # 但热会话的 import 与激活环境变量都还是旧的——同样判陈旧，重建（P09）
    ctx = getattr(worker, "launch_context", "") or ""
    if ctx and launcher_mod.context_key(python) != ctx:
        return True  # 含直接启动 ↔ Conda 激活的切换（conda 找回来了 / 被移走了）
    born = getattr(worker, "python_generation", "") or ""
    if not born:
        return False
    return projectenv.environment_generation(python) != born


def pin_of_worker(worker) -> EnvironmentDecision:
    """热会话自己的解释器（路径 + 来源 + 起会话那一刻的环境代）——写回重放、冷重放要钉的就是它，不是项目此刻的记录。"""
    return EnvironmentDecision(
        python=getattr(worker, "python", "") or "",
        source=getattr(worker, "python_source", "") or "",
        generation=getattr(worker, "python_generation", "") or "",
        launch_context=getattr(worker, "launch_context", "") or "",
        # 热会话带着的叠加环境（ROOT）也一并钉：重放 worker 与热会话同一环境，不再回头读项目记录
        env_overlay=getattr(worker, "env_overlay", None) or None,
    )


def _environment_changed() -> WorkerError:
    return WorkerError(
        "这个项目的解释器在检测之后变了，请重新准备再运行。", code=ENVIRONMENT_CHANGED
    )


#: 本线程当前钉住的解释器（`pinned_interpreter` 的作用域）：(项目键, EnvironmentDecision)。
_pin_scope = threading.local()


@contextlib.contextmanager
def pinned_interpreter(figures_dir: str | Path, decision: EnvironmentDecision | None):
    """在这个作用域里，同一项目的 `resolve_worker_python()` 回钉下的解释器，**不再读共享的项目记录**。

    起会话的依赖门（`SPAWN_GATES` → 联合计划 → 目标解释器）解析点多而深；决定已经落地之后它们必须看到同一个
    解释器，否则第一个脚本会为第二个脚本的解释器弹出依赖授权（Codex #820 r4221133355）。钉下的环境代对不上了
    （被重建）→ `environment_changed`，不替用户换。"""
    if decision is None or not decision.pinned:
        yield
        return
    prev = getattr(_pin_scope, "pin", None)
    _pin_scope.pin = (projectenv._key(figures_dir), decision)
    try:
        yield
    finally:
        _pin_scope.pin = prev


def _scoped_pin(figures_dir) -> EnvironmentDecision | None:
    cur = getattr(_pin_scope, "pin", None)
    if cur is not None and figures_dir is not None and cur[0] == projectenv._key(figures_dir):
        return cur[1]
    return None


def _launcher_error(exc: "launcher_mod.LauncherUnavailable") -> "WorkerError":
    """Conda 激活取环境失败 → 带稳定码 `conda_launcher_unavailable` 的 `WorkerError`（不降级成裸起）。"""
    return WorkerError(str(exc), code=exc.code)


def launch_env(
    lau,
    python: str,
    env: dict | None,
    overlay: dict | None,
    *,
    bundled: bool,
    run_env: dict | None = None,
) -> dict | None:
    """起 worker 子进程的完整 env：`worker_env` 的结果 + Conda 激活增量，再叠上 ROOT 之类的叠加环境（`rootenv`）。

    叠加层**最后**叠：内置 runtime 已经摘掉了 shell 的 `PYTHONPATH`（`bundled` 时叠加层替换而不是前置它），
    激活增量也不会盖掉它。叠加层只进这一次 Popen 的 env，不进 `ExecutionSpec`（spec 会进回执，不带安装路径）。"""
    popen_env = launcher_mod.merge_env(lau, python, env)
    if overlay:
        popen_env = rootenv.apply_overlay(popen_env, overlay, replace_pythonpath=bundled)
    if run_env and not runenv.is_empty(run_env):
        # 项目的运行环境变量（ADR 0221 修订 §九-2）：最后叠（用户明说要设的，盖过 Conda 激活与 ROOT 叠加层）；
        # 与桌面 native 同一个函数 `runenv.apply`
        popen_env = runenv.apply(popen_env, run_env)
    return popen_env


def _overlay_for(
    figures_dir: str | Path | None, python: str, pinned: "EnvironmentDecision | None"
) -> dict | None:
    """起这条解释器的 worker 要叠的环境（ROOT）：钉下的决定带着就只认它（与解释器同一次决定、不再读共享的项目记录），
    否则读项目记录里随这条解释器记着的那份。没有回 None。"""
    if pinned is not None and pinned.pinned:
        return pinned.env_overlay if same_python(pinned.python, python) else None
    if figures_dir is None or not python:
        return None
    return projectenv.remembered_overlay(figures_dir, python)


def _resolve_for_worker(
    figures_dir: str, script_name: str, pinned: EnvironmentDecision | None
) -> tuple[str, str]:
    """会话构造函数取解释器的唯一入口：给了钉下的值就只认它（环境代对不上 → `environment_changed`），
    否则才解析项目记录。"""
    if pinned is not None and pinned.pinned:
        if not pinned.matches(pinned.python):
            raise _environment_changed()
        return pinned.python, pinned.source
    return resolve_worker_python(figures_dir, script=script_name)


#: 解析解释器时可以并发预热的探测提供者：`fn(figures_dir, script) -> thunk | None`。thunk 只许往缓存里填、
#: 吞掉自己的失败（它是投机的，真正的调用方之后会照常重来一遍并抛自己的错）。`_acquire` 在「解析解释器」
#: 那一段把它们和解析并发跑，使解析里的 `import matplotlib` 体检与随后环境决定要量的事实探测重叠起来。
ENVIRONMENT_PREFETCHERS: list = []


def register_environment_prefetch(fn) -> None:
    if fn not in ENVIRONMENT_PREFETCHERS:
        ENVIRONMENT_PREFETCHERS.append(fn)


def likely_worker_python(figures_dir: str | Path) -> str:
    """解析大概率会落到哪条解释器（**纯读，不起进程**；猜错只是白预热一份缓存）：项目 / 全局已定下的，
    否则默认链条里第一条存在的候选。没有回空串。"""
    try:
        got = peek_worker_python(figures_dir)
        if got:
            return got[0]
        for cand, _source in _prioritized_candidates():
            if Path(cand).exists():
                return cand
    except (OSError, WorkerError):
        pass
    return ""


#: 「这个项目此刻的环境决定是纯空操作」的只读判据：`(figures_dir, script_name) -> bool`，只读设置与 `stat`，
#: 不起子进程、不写记录。今天只有 `deprepair.environment_decision_is_noop`。没人登记 = 不是空操作（预热不做）。
ENVIRONMENT_NOOP_CHECKS: list = []


def register_environment_noop_check(check) -> None:
    if check not in ENVIRONMENT_NOOP_CHECKS:
        ENVIRONMENT_NOOP_CHECKS.append(check)


def environment_decision_is_noop(figures_dir: str | Path, script_name: str) -> bool:
    return bool(ENVIRONMENT_NOOP_CHECKS) and all(
        check(str(figures_dir), script_name) for check in ENVIRONMENT_NOOP_CHECKS
    )


def register_environment_decider(decider) -> None:
    if decider not in ENVIRONMENT_DECIDERS:
        ENVIRONMENT_DECIDERS.append(decider)


def _workdir_needs_confirmation(figures_dir: str, script_name: str) -> bool:
    """`_workdir_gate` 的只读版：此刻会不会要用户确认。读不了证据按「要问」算——投机宁可不做。"""
    try:
        return bool(workdir.decision_for(figures_dir, script_name)["needs_confirmation"])
    except Exception:  # noqa: BLE001 —— 只用来决定投不投机，失败就不投机
        return True


def _workdir_gate(figures_dir: str, script_name: str) -> None:
    """工作目录那道门（U03，ADR 0057 §三）：要问就抛带 `confirmation` 载荷的
    `workdir_confirmation_required`。起新会话（`_new_worker`）与复用**没 build 成的**会话（`acquire`）
    过的是这同一处。"""
    try:
        workdir.resolve_mode(figures_dir, script_name)
    except workdir.ConfirmationRequired as exc:
        err = WorkerError(str(exc), code=workdir.ERROR_CONFIRMATION_REQUIRED)
        err.confirmation = dict(exc.payload)
        err.script_name = script_name
        raise err from None


_chart_retry = contextvars.ContextVar("chart_retry", default=None)


@contextlib.contextmanager
def chart_recovery_budget():
    """A chart operation shares one fallback across startup and dispatch."""
    token = _chart_retry.set(True)
    try:
        yield
    finally:
        _chart_retry.reset(token)


def take_recovery() -> bool:
    remaining = _chart_retry.get()
    if remaining is None:
        return True  # outside a chart request only the single startup fallback applies
    _chart_retry.set(False)
    return remaining


def _new_worker(
    script_name: str,
    figures_dir: str,
    entry: str,
    *,
    artifact_source=None,
    run=None,
    pinned: EnvironmentDecision | None = None,
    write_roots=None,
    task=None,
):
    """按可用性挑控制面。**任何失败都回退 Python 池**——渲染不能因为一个
    可选的加速件起不来就整个不可用。

    起会话之前先过工作目录那道门（U03，ADR 0057）：这个项目还没决定过 cwd、而脚本的
    静态证据说沙盒默认不够用（数据只在项目根找得到 / 两处同名不同值）时，**不猜、
    不就近替换、不自动切到真实 cwd**，抛 `workdir_confirmation_required`（载荷挂在
    `confirmation`）让调用方去问用户。四类入口都从这里起会话，所以这道门只有一处。
    """
    from . import workerd_client

    if task is None:
        with _seg("spawn_gate_ms"):
            # A snapshot-less preview can arrive while the user opens an
            # archived layout. A missing source cannot start a new execution
            # and must never enter the pool as an unobserved replacement.
            source, _ = execspec.safe_source_override(figures_dir, script_name, write_roots)
            if source is None:
                source = projectenv.contained_path(figures_dir, script_name)
            if source is None or not Path(source).is_file():
                error = WorkerError(
                    f"脚本文件不存在: {Path(script_name).name}（可能被移动或删除）",
                    code=SCRIPT_SOURCE_MISSING_CODE,
                )
                error.script_name = script_name
                raise error
            _workdir_gate(figures_dir, script_name)
        # 第二道门：依赖（U04，ADR 0061 §六）。判据住在 `deprepair`（它 import 本模块，所以这里
        # 不能反过来 import 它——它在 import 时把自己的门登记进 `SPAWN_GATES`）。门要问就抛带
        # `dependency_preparation` 载荷的 WorkerError；放行就什么都不做。
        # 检测钉下的解释器（`pinned`）：门里的一切解析与两个构造函数都只认它，不再读共享的项目记录
        # （Codex #820 r4221133355：否则会为另一个脚本的解释器弹授权，甚至先起在它上面再被拒）
        with _seg("spawn_gate_ms"), pinned_interpreter(figures_dir, pinned):
            for spawn_gate in SPAWN_GATES:
                spawn_gate(figures_dir, script_name)
    context = {"artifact_source": artifact_source} if artifact_source is not None else {}
    if task is not None:
        context["task"] = task
    if run is not None:
        context["run"] = run
    if write_roots is not None:
        context["write_roots"] = write_roots
    if pinned is not None and pinned.pinned:
        context["pinned"] = pinned
    if workerd_client.find_workerd():
        try:
            return WorkerdWorker(script_name, figures_dir, entry, **context)
        except (WorkerdUnavailable, WorkerError, OSError) as exc:
            if getattr(exc, "code", "") == ENVIRONMENT_CHANGED:
                raise  # 钉下的环境变了：回退到 Python 池也一样，不静默换
            if not take_recovery():
                if isinstance(exc, WorkerError):
                    raise
                raise WorkerError(str(exc), code="spawn_failed") from exc
            LOG.warning("workerd 会话建立失败，回退到 Python 渲染池: %s", exc)
            return EngineWorker(script_name, figures_dir, entry, **context)
    try:
        return EngineWorker(script_name, figures_dir, entry, **context)
    except WorkerError as exc:
        # Only an OS rejection at Popen itself can be retried before dispatch.
        # Never loop on a missing interpreter, access denial or resource limit.
        cause = exc.__cause__
        if (
            exc.code != "spawn_failed"
            or not isinstance(cause, OSError)
            or not (
                cause.errno in (errno.EAGAIN, getattr(errno, "ETXTBSY", -1))
                or getattr(cause, "winerror", None) == 32  # ERROR_SHARING_VIOLATION
            )
            or not take_recovery()
        ):
            raise
        LOG.warning(
            "Transient failure starting Python worker (errno %s). Retrying once.", cause.errno
        )
        return EngineWorker(script_name, figures_dir, entry, **context)


def one_shot(
    script_name: str,
    figures_dir: str,
    entry: str,
    *,
    script_inputs=None,
    artifact_source=None,
    run=None,
    pinned: EnvironmentDecision | None = None,
    write_roots=None,
    isolate_writes=None,
):
    """一次性 worker：**不进池、目录独立、用完即毁**。写回前的干净重放用。

    `isolate_writes`（仅写回校验用）：写回目标文件（项目里的原件）的绝对路径们。重放期间脚本对它们的**写**
    （`open("wb")` / `savefig(handle)` / `os.open` / `os.replace` 到目标 ……）被换到本 worker 目录里的暂存副本，
    原件在重放期间逐字节不变，所以调用方拿 prepare 时的指纹当基线就不会把重放自己的写误判成外部改动。
    机制见 `writetripwire.install_isolation`；暂存副本随 `discard()` 删掉整个 worker 目录一起消失。不与 `write_roots` 同用。

    热会话是长期活着的：build 之后经历过任意多次 override / 还原，applied 与
    originals 两表就是一份增量历史。写回要保证的是「重开这个项目、按这组
    patches 全量重放一次，得到的图与热态所见一模一样」——那就必须真的**从零
    起一个 worker 跑一遍脚本**，拿它的产物去覆盖用户原件（FigS3 那次文字全体
    错位，症状正是热会话状态 ≠ 全量重放）。

    两条控制面各有一处必须绕开的复用：

    * Python 池按 `(项目, 脚本)` 索引 —— 这里干脆不登记，调用方拿着引用用完
      `discard()`；
    * workerd 按 spawn 规格哈希复用会话（引用计数，见 ADR 0004）—— 目录不同
      argv 就不同，再加一个一次性 salt env 双保险，拿到的必然是独立会话。

    目录放在 ENGINE_CACHE 顶层（`_replay-…`）而不是数据目录别处：进程在写回
    途中被杀时，留下的空壳会被 `prune_engine_cache()` 当成最久未用的会话目录
    正常回收，不需要另写一套清理。

    `script_inputs`：脚本 `input()` 的答案（ADR 0099 §五）——传热态会话 build 时实际用到的那一组
    （`last_build_script_inputs`）。重放只按它严格作答、从不问人；不传 = 一问都答不上，脚本要输入就
    `script_needs_input`。热态 == 重放因此成立。口令那一问热态没有留值（T08）：重新问界面，没人能答就失败。
    """
    from . import workerd_client

    nonce = uuid.uuid4().hex
    slug = _cache_slug(figures_dir, script_name)
    base = ENGINE_CACHE / f"_replay-{nonce[:8]}-{slug}"
    with _lock:
        _oneshot_bases.add(str(base))
    try:
        policy = inputbroker.ReplayAnswers.of(script_inputs)
        context = {"artifact_source": artifact_source} if artifact_source is not None else {}
        if run is not None:
            # T03：冷重放跑的是**原来那条配置**（调用方从热会话 `worker.run` 取），不是项目此刻的任何配置
            context["run"] = run
        if write_roots is not None:
            # #898：冷重放也装同一份绊线（verify_replay / 写回重放跑的是「再跑一遍用户脚本」）
            context["write_roots"] = write_roots
        if isolate_writes:
            if write_roots is not None:
                raise ValueError("isolate_writes 不能与 write_roots 同用")
            # 暂存区放在一次性 worker 自己的目录里：discard() 删整个 base 时一并清掉
            context["write_roots"] = writetripwire.isolate_entries(
                base / "isolate", [str(p) for p in isolate_writes]
            )
        if pinned is not None and pinned.pinned:
            # 写回重放钉热会话自己的解释器与环境代：项目记录可能已被同项目的另一个脚本换成别的（#820 r4221133372）
            context["pinned"] = pinned
        worker = None
        if workerd_client.find_workerd():
            try:
                worker = WorkerdWorker(
                    script_name,
                    figures_dir,
                    entry,
                    base_dir=base,
                    extra_env={"TAVOTTO_REPLAY_NONCE": nonce},
                    **context,
                )
            except (WorkerdUnavailable, WorkerError, OSError) as exc:
                if getattr(exc, "code", "") == ENVIRONMENT_CHANGED:
                    raise
                LOG.warning("workerd 一次性会话建立失败，回退到 Python 渲染池: %s", exc)
        if worker is None:
            worker = EngineWorker(script_name, figures_dir, entry, base_dir=base, **context)
        worker.script_input_policy = policy
        return worker
    except BaseException:
        # 构造失败与正常 discard 走**同一套**删除：两条路径各有一套 Windows
        # 行为的话，只有一条会被用例覆盖到，另一条迟早悄悄回到 ignore_errors。
        _remove_oneshot_tree(base, script_name=script_name)
        with _lock:
            _oneshot_bases.discard(str(base))
        raise


def _remove_oneshot_tree(path: Path, *, script_name: str = "") -> bool:
    """删掉一次性 worker 的目录；返回**是否真的删掉了**。

    **不用 `ignore_errors=True`**：那个参数把 Windows 上的 sharing violation
    变成静默的空操作——调用方以为删干净了，ENGINE_CACHE 里却留着一棵谁也不
    认领的 `_replay-…`，然后在**别的**用例的全局断言里炸出来
    （run 32937999297 的 `_replay-…-fig_cbar.py` 就是这么来的）。

    正常情况只删一次。撞上 PermissionError / OSError 才做很短的有限退让
    （`_RMTREE_BACKOFF`，累计 0.35 秒封顶）：调用方已经 reap 过子进程，
    剩下的只可能是第三方扫描的瞬时占用。最终仍失败就**如实记日志**
    （exact path + 异常 + 尝试次数 + 脚本名）并返回 False——此时重放产物早已
    落盘，缓存收尾不值得让写回失败。
    """
    last: OSError | None = None
    for delay in _RMTREE_BACKOFF:
        if delay:
            time.sleep(delay)
        try:
            shutil.rmtree(longpath.long(path))
            return True
        except FileNotFoundError:
            return True  # 已经不在了 = 目标达成
        except OSError as exc:  # PermissionError 是它的子类
            last = exc
    LOG.warning(
        "一次性 worker 目录删除失败（%d 次尝试后放弃）: path=%s script=%s error=%r",
        len(_RMTREE_BACKOFF),
        path,
        script_name or "?",
        last,
    )
    return False


#: 导出重放的一次性会话在作业结束后最多闲置这么久：同一脚本的下一张图（界面「单独导出」一张图一个作业）接着用。
ONESHOT_LINGER = 30.0
#: 闲置期间多久看一次到期、内存与进程。
ONESHOT_LINGER_POLL = 1.0
#: 闲置会话占不占住项目文件夹按平台分（`_pins_project_folder`）；用例换它。
LINGER_OS = os.name


def _pins_project_folder(worker, figures_dir: str, platform: str | None = None) -> bool:
    """留着这个会话会不会挡住用户改项目文件夹的名字：Windows 上进程的工作目录及其上级改不了名、挪不走。
    工作目录在项目内（「在脚本目录里运行」那几档）才算；项目副本与会话沙盒在项目外。判不出按会挡。"""
    if (platform or LINGER_OS) != "nt":
        return False
    if getattr(worker, "replica", None) is not None:
        return False
    try:
        cwd = worker.spec.cwd
        return not cwd or Path(_norm_dir(cwd)).is_relative_to(_norm_dir(figures_dir))
    except (AttributeError, TypeError, OSError, ValueError):
        return True


@dataclass
class _ParkedOneShot:
    root: str
    key: tuple
    worker: object
    stamp: dict
    stop: threading.Event


_parked_lock = threading.Lock()
#: 全局最多一个闲置会话；`_parked_epoch` 在每次「该关了」时加一，让正在用它的作业结束后不再留下。
_parked: _ParkedOneShot | None = None
_parked_epoch = 0


def _linger_memory_tight() -> bool:
    """可用内存装不下几个会话了（读不到也算）：闲置的这一个立刻让出来。"""
    available = sysmem.available_memory_bytes()
    return available is None or available < 4 * SESSION_MEMORY_ESTIMATE


def parked_epoch() -> int:
    return _parked_epoch


def _unpark(entry=None) -> _ParkedOneShot | None:
    """摘下闲置会话（给了 `entry` 就只摘它），调用方负责接着用或 `discard`。"""
    global _parked
    with _parked_lock:
        if _parked is None or (entry is not None and _parked is not entry):
            return None
        taken, _parked = _parked, None
    taken.stop.set()
    return taken


def park_one_shot(figures_dir: str, key: tuple, worker, stamp: dict | None, epoch: int) -> None:
    """作业用完的一次性会话先留着；留不得（依赖核不了、进程没了、环境变了、内存紧、占住项目文件夹、
    期间有人要求关）就当场关。"""
    global _parked
    if (
        stamp is None
        or not worker.alive()
        or generation_stale(worker)
        or _linger_memory_tight()
        or _pins_project_folder(worker, figures_dir)
    ):
        discard(worker)
        return
    entry = _ParkedOneShot(_norm_dir(figures_dir), key, worker, stamp, threading.Event())
    with _parked_lock:
        if epoch != _parked_epoch:
            old = entry
        else:
            old, _parked = _parked, entry
    if old is not None:
        old.stop.set()
        discard(old.worker)
    if old is entry:
        return
    deadline = time.monotonic() + ONESHOT_LINGER

    def expire() -> None:
        while not entry.stop.wait(ONESHOT_LINGER_POLL):
            if time.monotonic() >= deadline or not worker.alive() or _linger_memory_tight():
                if _unpark(entry) is not None:
                    discard(worker)
                return

    try:
        threading.Thread(target=expire, name="tavotto-oneshot-linger", daemon=True).start()
    except RuntimeError as exc:  # 进程起不了新线程：没人看到期就不许留；导出本身已经成了
        LOG.warning("闲置一次性会话的到期线程起不来，当场关掉: %s", exc)
        if _unpark(entry) is not None:
            discard(worker)


def take_parked(key: tuple) -> tuple | None:
    """同一个键的闲置会话回 `(worker, stamp)`；别的键（或它已不能用）就地关掉，回 None。"""
    entry = _unpark()
    if entry is None:
        return None
    if entry.key != key or not entry.worker.alive() or generation_stale(entry.worker):
        discard(entry.worker)
        return None
    return entry.worker, entry.stamp


def close_parked(figures_dir: str | Path | None = None) -> None:
    """项目关闭 / 会话作废 / 进程退出：关掉闲置会话（给了项目只关它的）。"""
    global _parked_epoch
    target = _norm_dir(figures_dir) if figures_dir is not None else None
    with _parked_lock:
        _parked_epoch += 1
        entry = _parked
    if entry is not None and (target is None or entry.root == target):
        if _unpark(entry) is not None:
            discard(entry.worker)


def discard(worker) -> None:
    """关掉一次性 worker 并删掉它的目录。**绝不抛**——写回的成败与它无关。

    返回时的不变量（Windows 上尤其要紧）：

      1. 这条一次性 worker 已经不再运行；
      2. 子进程已经被 `wait()` 回收（不是「kill 发出去了」）；
      3. 父进程手里的 stdin / stdout / log 句柄已经关掉；
      4. `worker.base` 已被删除；
      5. 该 base 已从 `_oneshot_bases` 注销；
      6. 若最终仍删不掉，日志里有 exact path + 异常（绝不静默）。

    注销**排在删除之后**：退让重试期间目录仍算 active，免得后台
    `prune_engine_cache()` 与这里同时动同一棵树。最终删不掉也照样注销——
    留在集合里等于给那棵孤儿目录发了永久豁免，再没人回收得了它。
    """
    base = Path(worker.base)
    script_name = getattr(worker, "script_name", "")
    try:
        worker.shutdown()
    except Exception:  # noqa: BLE001 — 收尾动作不许连累主流程
        LOG.warning("一次性 worker 关停失败: %s", script_name, exc_info=True)
    try:
        _remove_oneshot_tree(base, script_name=script_name)
    finally:
        with _lock:
            _oneshot_bases.discard(str(base))


def _dir_size(path: Path) -> int:
    """目录占用字节数；读不动的条目跳过（宁可少算也不能把清理带崩）。"""
    import os

    total = 0
    for root, _dirs, files in os.walk(str(path)):
        for name in files:
            try:
                total += os.stat(os.path.join(root, name)).st_size
            except OSError:
                continue
    return total


def prune_engine_cache(
    max_bytes: int = ENGINE_CACHE_MAX_BYTES, keep: int = ENGINE_CACHE_KEEP
) -> int:
    """会话缓存目录按最后使用时间从旧到新删至预算内，返回删除数。

    口径与 `app.prune_render_cache()`（容量）+ `app.prune_backups()`（份数）
    一致，两条线谁先触发算谁的。排序依据是 `_touch()` 落盘的 mtime，不是创建
    时间——两者在这里差着几个月。

    **池里挂着的 worker 用的目录一律豁免**：删掉它正在写的 out/sandbox，下一次
    override 会以「文件不存在」的形式炸在用户脸上。豁免目录同样占着目录名额
    （它们本来就是最近用过的），但不计入容量账——按它们算容量只会让可删的那些
    被多删几个，白删。
    """
    with _lock:
        # 池里挂着的一律豁免，不筛 alive()：崩掉的那个键还留在池里，下一次
        # 请求会**原地重建**（`get()`），期间把目录删了正好撞上重建的 mkdir。
        # 一次性 worker（写回的干净重放）与正在锁外创建的在飞会话目录（含已作废未收尾）同样豁免
        busy = (
            {str(w.base) for w in _workers.values()}
            | {p.base for p in _inflight.values() if p.base}
            | {p.base for ps in _obsolete_inflight.values() for p in ps if p.base}
            | set(_oneshot_bases)
        )
    try:
        entries = [p for p in ENGINE_CACHE.iterdir() if p.is_dir()]
    except OSError:  # 缓存目录还没建起来
        return 0
    items = []
    for p in entries:
        if str(p) in busy:
            continue
        try:
            items.append((p.stat().st_mtime, p, _dir_size(p)))
        except OSError:
            continue
    items.sort(key=lambda it: it[0])  # 最久未用的排前面
    total = sum(size for _, _, size in items)
    count = len(entries)
    removed = 0
    for _mtime, path, size in items:
        if total <= max_bytes and count <= keep:
            break
        try:
            shutil.rmtree(longpath.long(path))
        except OSError:  # Windows 上被占用/无权限：跳过这一个，别中断整体
            LOG.warning("引擎缓存目录删除失败，跳过: %s", path)
            continue
        total -= size
        count -= 1
        removed += 1
    if removed:
        LOG.info(
            "引擎缓存清理: 删除 %d 个会话目录（预算 %dMB / %d 个）",
            removed,
            max_bytes // (1024 * 1024),
            keep,
        )
    return removed


def _schedule_prune() -> None:
    """后台清一次引擎缓存（最多每 _PRUNE_INTERVAL 一次）。

    挂在「新建了一个会话目录」上——与 `prune_render_cache()` 挂在「刚写了一个
    新缓存文件」上同一个道理：只有增量出现时才值得回收。放后台线程是因为
    要遍历整棵缓存树，不能让用户的第一次渲染多等这一趟磁盘。
    """
    global _last_prune
    now = time.time()
    if now - _last_prune < _PRUNE_INTERVAL:
        return
    _last_prune = now
    threading.Thread(target=prune_engine_cache, daemon=True, name="mm-engine-cache-prune").start()


#: 环境占用的**唯一一张表**在 `envlease`（ADR 0021 §6）。本模块从 2026-08-28
#: 起是它的消费者：`_mutating` 曾经住在这里，而 native 会话不经过池，那把锁
#: 对它**机制上不可见**——不是漏了一个分支，是实现方式决定的。搬走之后
#: safe worker / native 会话 / pip 安装问的是同一张表。
#:
#: 下面这几个名字是**兼容外壳**，语义逐条不变（`tests/test_dependency_repair.py`
#: 的既有用例一个字没改就该继续绿）。
EnvironmentBusy = envlease.EnvironmentBusy
ENVIRONMENT_MUTATING = envlease.ENVIRONMENT_MUTATING
env_key_of = envlease.env_key_of
is_mutating = envlease.is_mutating
note_mutating_python = envlease.note_mutating_python


def shutdown_workers_using(python: str) -> int:
    """把用这条解释器的会话全部关掉；回关了几个。

    安装开始前必须做：磁盘上的 site-packages 正在变，而一个已经起来的
    worker 的 `sys.modules`、已加载的动态库、import 缓存**都不会**跟着变。
    让它继续接渲染请求，用户看到的是「装完了还是老错误」或者更糟——半新
    半旧的一次 import。

    **只收得掉池里的**。native 会话的进程属主是 `tavotto run` CLI，不是
    sidecar——它由 `envlease` 那条反方向的拒绝挡住（有活跃 native 会话时
    根本不允许开始安装），而不是被这里杀掉。杀用户正在跑的脚本从来不是
    一个可以由"我要装个包"触发的动作。
    """
    close_parked()
    with _lock:
        keys = [k for k, w in _workers.items() if same_python(w.python, python)]
        _invalidate_inflight_locked(
            lambda _k, p: same_python(p.python, python),
            force=False,
            allow_waiter_retry=False,
        )
        victims = _detach_for_retirement(keys)
        _remember_retirements(victims)
    for key, w in victims:
        threading.Thread(target=_shutdown_retired, args=(key, w), daemon=True).start()
    return len(victims)


def _worker_busy(w) -> bool:
    """这条会话此刻有请求在飞：EngineWorker 的请求持着 `w.lock`；WorkerdWorker 的 `lock` 只是兼容占位、请求期间并不持有，
    它的在飞请求由 `hold()` 计数（`_call` 里）。

    「取到会话、还没发第一条请求」的租约（`ACQUIRE_LEASE`）**不算**：普通渲染每次取会话都立一个，命中缓存就不发请求、
    租约挂满 30 秒——拿它判在用，跑完脚本半分钟内撤销都会被拒（#3107 e2e）。那个窗口由 `retire_idle_workers_using`
    在句柄上关：先立 `_evicted` 再判，迟到的请求一个字节不写、按 LRU 淘汰同一条路换会话重来。"""
    return w.lock.locked() or getattr(w, "_holds", 0) > 0


def busy_workers_using(python: str) -> int:
    """池里用这条解释器、此刻有人在用的 worker 数（`_worker_busy` 与未作废的在飞创建）。"""
    with _lock:
        return sum(
            1 for w in _workers.values() if same_python(w.python, python) and _worker_busy(w)
        ) + sum(
            1 for p in _inflight.values() if not p.invalidated and same_python(p.python, python)
        )


def retire_idle_workers_using(python: str) -> int | None:
    """用这条解释器的 worker **全都空闲**才收，回收了几个；有一条在用就一个都不收、回 `None`。

    「判空闲」与「摘出池」在同一把 `_lock` 里：判定之后不会有调用方再从表里取到它们（取会话也走 `_lock`），
    不留「判完空闲、又来一个请求、随后被收掉」的窗口。收尾（优雅关停）与 `shutdown_workers_using` 同一条异步路径。"""
    close_parked()
    with _lock:
        if any(not p.invalidated and same_python(p.python, python) for p in _inflight.values()):
            return None
        keys = [k for k, w in _workers.items() if same_python(w.python, python)]
        ws = [_workers[k] for k in keys]
        # 先立牌、再判在用——与请求方「先占（拿 `w.lock` / 进 `hold()`）、再看 `_evicted`」成对：两边都是先写后读，
        # 必有一方看见对方。判在用之后才来的请求看见牌，按 LRU 淘汰那条路一个字节不写、换会话重来（`extra["evicted"]`）；
        # 已经占上的，这里看得见、整体放弃并把牌摘回原样
        prior = [getattr(w, "_evicted", False) for w in ws]
        for w in ws:
            w._evicted = True
        if any(_worker_busy(w) for w in ws):
            for w, was in zip(ws, prior):
                w._evicted = was
            return None
        victims = _detach_for_retirement(keys)
        _remember_retirements(victims)
    for key, w in victims:
        threading.Thread(target=_shutdown_retired, args=(key, w), daemon=True).start()
    return len(victims)


@contextlib.contextmanager
def mutating_environment(
    key: str, python: str = "", *, shutdown: bool = True, cancel: threading.Event | None = None
):
    """安装期间独占一个环境：挡住新会话、先把旧会话收掉。

    独占语义整个在 `envlease.mutating()`（三方共用的那一份）；本函数只多做
    池自己的那件事——**把池里用这个解释器的 worker 收掉**。

    `shutdown=False` 是受管环境**换代**（U04，ADR 0061 §五）用的：新的一代建在另一个
    目录里，active 那一代的 site-packages 一个字节不动，旧代上的 worker 可以跑完——
    锁仍然登记（新会话不起、包管理的原地作业不并发），只是不杀。
    """
    from . import envfilelock

    # `cancel`：别的进程握着环境锁、本调用排队等时，用户取消就立刻停（抛 `EnvironmentBusy(cancelled)`），
    # 进程内租约随 with 退出释放，不会白占着等
    with (
        envlease.mutating(key, python),
        envfilelock.wait_policy(cancel=cancel),
        envfilelock.hold(key, python),
    ):
        if python and shutdown:
            shutdown_workers_using(python)
        yield


def safe_workers_using(python: str) -> int:
    """池里有几个 worker 在用这条解释器（`envlease.state_of` 的输入，含未作废的在飞创建）。"""
    with _lock:
        return sum(1 for w in _workers.values() if same_python(w.python, python)) + sum(
            1 for p in _inflight.values() if not p.invalidated and same_python(p.python, python)
        )


def chart_session_lost(worker, error: WorkerError) -> bool:
    """Confirm an unexpected fixed-chart exit or a missing supervisor session.

    A closed pipe alone does not establish an exit. A stop, retirement or
    fence must never start another attempt.
    """
    report = error.extra.get("exit")
    exited = (
        error.code == "session_dead"
        and isinstance(report, dict)
        and not report.get("lingered")
        and any(type(report.get(k)) is int for k in ("code", "signal"))
    )
    missing = isinstance(worker, WorkerdWorker) and error.code == "unknown_session"
    if error.extra.get("chart_error") or not (exited or missing):
        return False
    with _lock:
        return (
            getattr(worker, "task_kind", None) == "chart"
            and not getattr(worker, "_retirement_requested", False)
            and not _is_fence_holder(worker)
            and any(w is worker for w in _workers.values())
            and not worker.alive()
        )


def acquire_chart(figures_dir):
    """Fixed chart task in the ordinary pool; no script or independent admission."""
    return acquire("", str(figures_dir), "__main__", task="chart")[0]


def get(
    script_name: str,
    figures_dir: str,
    entry: str,
    *,
    artifact_source=None,
    run=None,
    write_roots=None,
) -> EngineWorker:
    """取（或重建）某脚本的 worker；崩溃的自动换新；超出 max_alive() 按 LRU 淘汰。

    `write_roots`（#898）：给了就是带写入根绊线的会话（MCP 来源），与不带的是两条（见 `_worker_key`）。"""
    context = {"artifact_source": artifact_source} if artifact_source is not None else {}
    if run is not None:
        context["run"] = run
    if write_roots is not None:
        context["write_roots"] = write_roots
    return acquire(script_name, figures_dir, entry, **context)[0]


def acquire(
    script_name: str,
    figures_dir: str,
    entry: str,
    *,
    artifact_source=None,
    run=None,
    pinned: EnvironmentDecision | None = None,
    write_roots=None,
    task=None,
) -> tuple[EngineWorker, bool]:
    """`get()` + 「这条会话是不是**这次调用**建的」——所有权在 `_lock` 里一并给出。

    调用方要判「谁拥有这条会话」时不许拿 `peek()` 的快照去猜：两个调用方都在建
    会话之前看到「没有」，都会以为自己是主人，而池里只建了一条（Codex #451 P1）。
    `created` 只有一次调用拿到 True。
    """
    segments: dict = {}
    outer = getattr(_TRACE, "cur", None)
    _TRACE.cur = segments
    try:
        return _acquire(
            script_name,
            figures_dir,
            entry,
            segments,
            artifact_source=artifact_source,
            run=run,
            pinned=pinned,
            write_roots=write_roots,
            **({"task": task} if task else {}),
        )
    finally:
        _TRACE.cur = outer
        _TRACE.last = segments
        _TRACE.count = getattr(_TRACE, "count", 0) + 1


def _foreground_visits(worker, key, alive):
    """同项目的活脚本会话共用一条有界的前台访问记录。只在池锁内用。

    不保存路径、脚本、运行参数或 worker 引用。进程内散列只影响淘汰顺序，
    绝不用于会话查找、身份确认或重放。最后一条会话退役后没有全局记录。
    """
    if len(key) < 2 or not key[1]:  # 固定 chart 任务
        return ()
    visits = getattr(worker, "_foreground_visits", None)
    if not isinstance(visits, collections.deque):
        for other, peer in alive:
            if other[0] == key[0]:
                visits = getattr(peer, "_foreground_visits", None)
                if isinstance(visits, collections.deque):
                    break
        else:
            # 只识别两轮，每轮至多是默认容量上界的两倍。
            visits = collections.deque(maxlen=4 * MAX_ALIVE_CEILING)
        worker._foreground_visits = visits
    token = hash(key)
    if not visits or visits[-1] != token:
        visits.append(token)
    return visits


def _eviction_order(candidates, visits):
    """默认后台先走、其余 LRU。只有两次完整的相同轮转才推断下一张图。"""
    ordered = sorted(
        candidates,
        key=lambda kv: (getattr(kv[1], "_background_only", False) is not True, kv[1].last_used),
    )
    if (
        len(ordered) < 3
        or len(visits) < 2 * (len(ordered) + 1)
        or getattr(ordered[0][1], "_background_only", False) is True
    ):
        return ordered
    history = list(visits)
    # 每轮只计不同脚本。同一图连续调用（如 build → override）已折成一次。
    period = next((i for i in range(1, len(history) // 2 + 1) if history[-1 - i] == history[-1]), 0)
    if period <= len(ordered):
        return ordered
    cycle = history[-period:]
    if len(set(cycle)) != period or history[-2 * period : -period] != cycle:
        return ordered
    # 中途另一个项目、后台或一次实际派发改变了顺序，就不再猜。保护刚离开的
    # 会话（用户可能立即切回），其余先回收预计最晚才会再用的，留下即将要用的。
    live = [hash(k) for k, _ in ordered]
    if live[-1] != cycle[-2] or live != [k for k in cycle if k in live]:
        return ordered
    return [*reversed(ordered[:-1]), ordered[-1]]


def _unconfirmed_ids_locked() -> set[int]:
    """（须持 `_lock`）未确认关闭的退役句柄与围栏占位对象 id 集合。"""
    unconfirmed = {id(old) for olds in _pending_retirements.values() for old in olds}
    unconfirmed.update(id(old) for old in _workers.values() if is_fenced(old))
    return unconfirmed


def _inflight_count_locked(*, exclude_key: tuple[str, ...] | None = None) -> int:
    """（须持 `_lock`）当前正在锁外创建或关闭的在飞占位总数（含已作废未收尾）。"""
    active = sum(1 for k in _inflight if k != exclude_key)
    obsolete = sum(len(ps) for k, ps in _obsolete_inflight.items() if k != exclude_key)
    return active + obsolete


def _invalidate_inflight_locked(
    predicate: Callable[[tuple[str, ...], _PendingSpawn], bool],
    *,
    force: bool = False,
    allow_waiter_retry: bool = False,
) -> list[_PendingSpawn]:
    """（须持 `_lock`）作废命中的在飞占位并立即移出 `_inflight`（转入 `_obsolete_inflight` 直到关闭确认）。

    同时扫描已在 `_obsolete_inflight` 中的匹配占位，供 `force=True` / `force_cancel()` /
    `shutdown_all(wait=True)` 升级强杀标记并同步等待其收尾。
    """
    hits: list[_PendingSpawn] = []
    for k in list(_inflight):
        pending = _inflight[k]
        if not predicate(k, pending):
            continue
        pending.invalidated = True
        if force:
            pending.invalidate_force = True
        pending.waiter_retry = allow_waiter_retry
        del _inflight[k]
        _obsolete_inflight.setdefault(k, []).append(pending)
        hits.append(pending)
    for k, pendings in _obsolete_inflight.items():
        for pending in pendings:
            if pending in hits or not predicate(k, pending):
                continue
            if force:
                pending.invalidate_force = True
            if not allow_waiter_retry:
                pending.waiter_retry = False
            hits.append(pending)
    return hits


def _finish_inflight_locked(
    key: tuple[str, ...],
    pending: _PendingSpawn,
    *,
    worker=None,
    error: BaseException | None = None,
    close_confirmed: bool | None = None,
) -> None:
    """（须持 `_lock`）结束单次在飞创建：从 `_inflight` / `_obsolete_inflight` 摘除、写结果并唤醒等待者。"""
    if _inflight.get(key) is pending:
        del _inflight[key]
    obsolete = _obsolete_inflight.get(key)
    if obsolete is not None:
        kept = [item for item in obsolete if item is not pending]
        if kept:
            _obsolete_inflight[key] = kept
        else:
            _obsolete_inflight.pop(key, None)
    if worker is not None:
        pending.worker = worker
    if error is not None:
        pending.error = error
    if close_confirmed is not None:
        pending.close_confirmed = close_confirmed
    pending.event.set()


def _close_obsolete_worker(key: tuple[str, ...], worker, *, force: bool = False) -> bool:
    """在池锁外关闭已作废的在飞新建 worker；返回关停是否已确认（可退役句柄确认后销账并唤醒名额等待者）。"""
    retirable = (
        isinstance(worker, WorkerdWorker)
        or callable(getattr(worker, "_terminate_and_reap", None))
        or getattr(worker, "_fenced", False) is True
    )
    confirmed = False
    try:
        try:
            close = getattr(worker, "force_kill", None) if force else None
            result = close() if callable(close) else worker.shutdown()
            confirmed = result is True if retirable else result is not False
        except Exception:  # noqa: BLE001 — 收尾异常时保留退役屏障
            LOG.warning(
                "作废的在飞 worker 关停失败，保留会话退役屏障: %s",
                getattr(worker, "script_name", "?"),
            )
            confirmed = False
        if confirmed and retirable:
            _forget_retirement(key, worker)
        return confirmed
    finally:
        with _retire_done:
            if hasattr(worker, "_retiring"):
                worker._retiring = False
            _retire_done.notify_all()


def _finalize_acquire_locked(
    key: tuple[str, ...],
    w,
    *,
    cap: int,
    background: bool,
    created: bool,
) -> int:
    """（须持 `_lock`）更新租约 / LRU 时间并按上限执行淘汰，返回本次淘汰条数。"""
    if not background:
        # 只有前台取会话才刷新 LRU 时间并摘掉「仅后台用过」标记；邻居补渲染命中热会话时两样都不动
        w.last_used = time.time()
        w._background_only = False
    w._lease_until = time.monotonic() + ACQUIRE_LEASE
    evicted = 0
    unconfirmed = _unconfirmed_ids_locked()
    with _seg("evict_ms"):
        alive = [(k, x) for k, x in _workers.items() if id(x) not in unconfirmed and x.alive()]
        visits = () if background else _foreground_visits(w, key, alive)
        available = max(0, cap - len(unconfirmed))
        if len(alive) > available:
            # 多收几条的内存压力、未确认的关闭和后台补图都不按轮转推断。
            rotating = created and not unconfirmed and len(alive) == available + 1
            stale = _eviction_order(
                [(k, x) for k, x in alive if x is not w], visits if rotating else ()
            )
            for vkey, victim in stale:
                if evicted >= len(alive) - available:
                    break
                if _is_fence_holder(victim):
                    continue
                if background and not getattr(victim, "_background_only", False):
                    continue
                # A busy oldest worker must not shield the entire idle
                # tail. Make the claim atomic with hold() registration.
                with _holds_lock:
                    if _is_leased(victim):
                        continue
                    victim._evicted = True
                LOG.info("worker LRU 淘汰: %s", victim.script_name)
                victims = _detach_for_retirement([vkey])
                _remember_retirements(victims)
                threading.Thread(target=_shutdown_retired, args=(vkey, victim), daemon=True).start()
                evicted += 1
    return evicted


def _acquire(
    script_name: str,
    figures_dir: str,
    entry: str,
    segments: dict,
    *,
    artifact_source=None,
    run=None,
    pinned: EnvironmentDecision | None = None,
    write_roots=None,
    task=None,
) -> tuple[EngineWorker, bool]:
    artifact_source = figcapture.selected_artifact_context(artifact_source)
    key = _worker_key(
        figures_dir,
        script_name,
        artifact_source,
        run,
        **_roots_kw(write_roots),
        **({"task": task} if task else {}),
    )
    created = False
    cause = "new"
    evicted = 0
    # 「换不换解释器」要在锁外、查租约之前决定（见下）；锁外那次「能不能复用」只是窥视——窥视说能复用、
    # 进锁时它却死了 / 换了入口，就得出锁把决定补上再来一遍（Codex #562 P2），否则锁内重建走到只读的
    # 依赖门，本该自动改用的只会弹框。第二遍一定已经决定过，所以最多两遍。
    force_decide = False
    rewarms = 0
    invalidation_retries = 0
    watcher_synced = False
    needs_watch_sync = False
    retiring = ()
    closing: list = []
    retire_deadline: float | None = None
    # One acquisition owns one immutable environment decision, including a
    # caller's preparation pin. Watcher/retirement waits must not reselect from
    # a shared project record another script may have changed meanwhile.
    pin = pinned if pinned is not None and pinned.pinned else None
    background = current_purpose() != PURPOSE_FOREGROUND
    stale_copies = 0
    while True:
        # 上限在池锁**外**取（macOS 读内存是子进程）；同一次取会话内每一圈重取，缓存让它几乎免费
        cap = max_alive(incoming=None if background else key)
        if retiring:
            with _seg("retire_wait_ms"):
                _confirm_retirements(key, retiring)
            retiring = ()
        if closing:
            with _seg("retire_wait_ms"):
                if _wait_for_retirement(closing, retire_deadline):
                    retire_deadline = None
            closing = []
        if needs_watch_sync:
            # Only a new/replacement execution boundary, never a hot render.
            # This must stay outside _lock (watcher -> refresh -> pool).
            observer = COLD_ACQUIRE_OBSERVER
            if observer is not None and task is None:
                with _seg("watch_sync_ms"):
                    observer(figures_dir, script_name)
            watcher_synced = True
            needs_watch_sync = False
        # **在锁外**算这个项目现在该用哪个解释器：worker 构造函数自己也会调它，
        # 在 `_lock` 里再调一次就是自锁。缓存命中时这是一次字典查询。首开的发现 + 体检
        # （U03）也发生在这里——在起任何会话**之前**，脚本目录决定从哪层往上找 venv。
        decided = task is not None or not ENVIRONMENT_DECIDERS or pin is not None
        prefetch: list = []
        # 后台预热（`PURPOSE_PREWARM`，ADR 0160 §6）不投机：预热只在环境决定是空操作时放行，而这里的事实探测会起
        # 子进程——跑在下面那道「决定前先问空操作」的硬挡**之前**，放进来就绕过了它。
        if not decided and ENVIRONMENT_PREFETCHERS and current_purpose() != PURPOSE_PREWARM:
            _w0 = _workers.get(key)  # 已有活会话：多半能复用、用不着决定，不投机
            # 工作目录那道门（`_workdir_gate`，ADR 0057 §三）要问时一个进程都不许起：预取在门**之前**，这里只读
            # 判一次，要问就不投机；真正的报错仍由下面原来的顺序抛出。
            if (_w0 is None or not _w0.alive()) and not _workdir_needs_confirmation(
                figures_dir, script_name
            ):
                prefetch = [
                    t for t in (f(figures_dir, script_name) for f in ENVIRONMENT_PREFETCHERS) if t
                ]
        try:
            with _seg("resolve_python_ms"):
                if pin is not None:
                    want_python = pin.python
                elif prefetch:
                    want_python = run_probes_concurrently(
                        lambda: resolve_worker_python(
                            figures_dir, script=None if task else script_name
                        )[0],
                        *prefetch,
                    )[0]
                else:
                    want_python = resolve_worker_python(
                        figures_dir, script=None if task else script_name
                    )[0]
        except WorkerError as exc:
            # 默认链条里没有任何能跑的解释器（`no_worker_python`）时，项目 venv / 别处发现的用户环境也许能跑：
            # 检测要先于「第一次解析失败」之后的一切（Codex #820 r4221391630），否则只经池的入口（渲染已有素材、
            # 旧试运行、MCP）永远等不到自动检测。显式选择失效等其它错误照旧原样抛出。
            if decided or getattr(exc, "explicit", None) or exc.code != "no_worker_python":
                raise
            want_python = ""
        if not decided and (
            force_decide or not want_python or not _reusable(key, entry, want_python)
        ):
            # 要起新会话：先让「换不换解释器」的决定落地，再按决定之后的世界解析、查租约——
            # 下面的 `is_mutating` 与 `_new_worker()` 里构造函数解析到的必须是同一个解释器。
            # 也在锁外：决定可能要体检若干个候选解释器（子进程），不能占着整个池的锁。
            if current_purpose() == PURPOSE_PREWARM and not environment_decision_is_noop(
                figures_dir, script_name
            ):
                # 后台预热只许走「决定是纯空操作」的路：真决定会体检候选、跑项目自带的解释器、写项目记录——
                # 用户什么都没点，不做。留给第一次真渲染（前台路径一行不变）
                raise WorkerError(
                    "environment decision needed; prewarm skipped", code=PREWARM_NEEDS_DECISION
                )
            with _seg("env_decide_ms"):
                for decide in ENVIRONMENT_DECIDERS:
                    got = decide(figures_dir, script_name)
                    if isinstance(got, EnvironmentDecision) and got.pinned:
                        pin = got
            # 决定带回了「检测出的解释器」就只认它，不再解析共享的项目记录（别的脚本可能刚把它换了）
            with _seg("resolve_python_ms"):
                want_python = (
                    pin.python
                    if pin
                    else resolve_worker_python(figures_dir, script=None if task else script_name)[0]
                )
            decided = True
        if pin is not None and not pin.matches(pin.python):
            raise _environment_changed()
        _refuse_if_mutating(want_python)
        if want_python:
            # 需要 Conda 激活的解释器：激活捕获（最长一个超时）在池锁**外**做完；锁内起会话只命中缓存
            try:
                with _seg("launcher_prewarm_ms"):
                    launcher_mod.prewarm(want_python)
            except launcher_mod.LauncherUnavailable as exc:
                raise _launcher_error(exc) from exc
        wait_inflight: _PendingSpawn | None = None
        wait_obsolete: _PendingSpawn | None = None
        wait_slot_seq: int | None = None
        pending: _PendingSpawn | None = None
        old_w = None
        why = ""
        with _pool_lock():
            existing_inflight = _inflight.get(key)
            existing_obsolete = _obsolete_inflight.get(key)
            if existing_inflight is not None:
                # 同一键已有活跃线程在锁外创建：出锁等待那一次完成，绝不重复起进程，也不阻塞别的键
                wait_inflight = existing_inflight
            elif existing_obsolete:
                # 该键上一条在飞创建已被作废、正在收尾：先等它关闭并清理 workerd by_hash / base 目录，再另起新会话
                wait_obsolete = existing_obsolete[0]
            else:
                w = _workers.get(key)
                if w is not None and is_fenced(w):
                    # 上一次强制关闭未确认而保留的句柄（#837）：不能当「已死」丢掉再按同一规格重开——
                    # close 若没到达 workerd，open_session 会按 by_hash 复用旧会话和旧的已构建图。
                    # 先重试关闭（有界；对已关的会话是幂等成功），确认了才放行；仍未确认就如实拒绝。
                    # 关闭正由另一线程（force_cancel）进行中：不在池锁里阻塞等它，直接拒绝，让调用方稍后重试。
                    # 重试关闭走退役登记的同一条路（`_confirm_retirements`，在池锁 / 监视锁之外）：围栏句柄登记在
                    # `_pending_retirements`，确认后由它连同表里的占位一起摘掉。
                    if getattr(w, "_closing", False):
                        raise WorkerError("旧渲染会话正在关闭，请重试", code="session_dead")
                    _remember_retirements([(key, w)])
                    retiring = tuple(_pending_retirements.get(key, ()))
                    continue
                if w is not None:
                    if not w.alive():
                        why = "已死"
                    elif w.entry != entry:
                        why = "入口已变"
                    elif not same_python(w.python, want_python):
                        # **worker 身份包含解释器**（ADR 0018）：项目自动切到 .venv 之后
                        # 还复用那条内置 runtime 起的会话，用户看到的就是「明明切了环境，
                        # 还是报缺包」。判据与 `entry` 那条同形，不另起一套 key。
                        why = "渲染解释器已变"
                    elif generation_stale(w) or (pin is not None and not pin.matches_worker(w)):
                        # 同一路径、环境却被原地重建过（r4232403630）：缓存的进程还握着旧 / 混合的包。拆掉它，
                        # 重建出来的新会话再过下面「起出来的与钉下的对不上就 environment_changed」那一道
                        why = "环境代已变"
                    elif getattr(w, "env_overlay_key", "") != rootenv.generation_of(
                        _overlay_for(figures_dir, want_python, pin)
                    ):
                        # 叠加环境（ROOT）变了：同一个解释器路径，带不带 / 带哪个 ROOT 起的进程不是同一个环境
                        why = "叠加环境已变"
                    elif not _aliases_current(w, figures_dir, script_name):
                        # 会话是按旧图名别名表起的（ADR 0162）：同名不同脚本刚被分开登记，这条会话里的图还叫原名，
                        # 编辑请求按登记图名找不到它——重起一条按新别名收图的
                        why = "图名别名已变"
                    elif not _remap_current(w, figures_dir):
                        # 会话是按旧改指表起的（ADR 0106 §五）：`shutdown_all` 摘掉之后仍在起的那条，
                        # 可能在改动之后才登记进池——复用它就是拿旧映射画图
                        why = "改指表已变"
                    elif getattr(w, "replica", None) is not None and w.build_failed:
                        # ADR 0255：失败的那次已经改动过它的副本，用户这之后的修改也不在里面——重跑要一份新的
                        why = "副本已用过"
                unconfirmed = _unconfirmed_ids_locked()
                if background and (w is None or why):
                    # 后台补渲染（邻居图）需要一条新会话：池里**别的**活会话（含活跃与已作废未收尾的在飞创建）
                    # 已占满上限就不做——起它就得淘汰一个前台会话，而这次渲染没有人在等。
                    # 放在 `needs_watch_sync` 之前：被拒的请求不触碰观察者
                    other_inflight = _inflight_count_locked(exclude_key=key)
                    if (
                        sum(
                            1
                            for k, x in _workers.items()
                            if k != key and id(x) not in unconfirmed and x.alive()
                        )
                        + len(unconfirmed)
                        + other_inflight
                        >= cap
                    ):
                        raise WorkerError(
                            "后台补渲染暂缓：会话已满，保留旧画面",
                            code=BACKGROUND_DEFERRED,
                        )
                if (w is None or why or getattr(w, "build_failed", False)) and not watcher_synced:
                    needs_watch_sync = True
                    continue
                if w is None or why:
                    retiring = tuple(_pending_retirements.get(key, ()))
                    if retiring:
                        continue  # bounded close confirmation is outside every pool/watch lock
                    if len(unconfirmed) >= cap:
                        # Unknown retirements count against cold-session capacity.
                        # Never drop a fence merely to admit a different script.
                        # 其中只是**正在正常收尾**的（刚被 LRU 淘汰）不是「关不掉」：出锁等它收完再来，名额照样不超。
                        # 图数多过上限时整画布改样式，每张图都会走到这里。
                        closing = [
                            old
                            for olds in _pending_retirements.values()
                            for old in olds
                            if getattr(old, "_retiring", False) is True
                        ]
                        if retire_deadline is None:
                            retire_deadline = time.monotonic() + RETIRE_WAIT
                        if closing and time.monotonic() < retire_deadline:
                            continue
                        raise WorkerError("旧渲染会话尚未确认关闭，请重试", code="session_dead")
                if (w is None or why) and not decided:
                    force_decide = True
                    continue  # 出锁：决定要体检子进程，不能占着池锁
                if w is not None and not why:
                    if getattr(w, "build_failed", False):
                        # 活着、上一次跑完的 build 失败了：下一次用它就是在它起会话时的 cwd 里**重跑整个脚本**——
                        # 那是一次新的执行，要过与起新会话同一道门。门在它起会话之后变了（静态证据变了：数据出现在
                        # 项目根 / 两处同名）时，这里就停下来问，与准备接口、新会话同一个 code（QA 2026-09-24 PATH-B3）。
                        # 会话本身不动；用户答完 `PATCH /api/engine/workdir` 会收掉这个项目的全部会话。
                        # 判据是 `build_failed` 不是 `not built`（Codex #599 P2）：**正在 build 的**会话 `built` 也是
                        # False，第二个调用方只是在 worker 锁上排队、复用那次 build 的结果，不会重跑脚本，不该被拦。
                        # 已 build 的热态会话同理不过门。已知边界：排在一次**将要失败**的 build 后面的调用方，进门时它还
                        # 没失败，这里看不见——它随后会自己再跑一次 build；这一窗口与起会话本身的竞态同形，不在这里加锁。
                        _workdir_gate(figures_dir, script_name)
                    evicted = _finalize_acquire_locked(
                        key, w, cap=cap, background=background, created=False
                    )
                    break
                # 前台并发冷启动容量限流：把活跃与待收尾的在飞创建一并算进 `max_alive()`，避免多图同开时
                # 同时拉起远超上限的子进程推高内存峰值。
                # 只在 `inflight_count > 0` 时让路等待（保证无死锁：已进场创建者不反向等名额，收尾必推进序号），
                # 同时不计入带租约/忙中的受保护会话（保留 `test_pool_lru_lease` 的软上限语义，永不卡死在忙会话上）。
                inflight_count = _inflight_count_locked()
                if inflight_count > 0:
                    other_idle = sum(
                        1
                        for k, x in _workers.items()
                        if k != key
                        and id(x) not in unconfirmed
                        and x.alive()
                        and not _is_fence_holder(x)
                        and not _is_leased(x)
                    )
                    if other_idle + len(unconfirmed) + inflight_count >= cap:
                        wait_slot_seq = _spawn_slot_seq
                if wait_slot_seq is None:
                    # 需要新建（或重建）会话：锁内再查一次装包租约（锁序 `_lock` → envlease 内部锁，没有反向嵌套），
                    # 登记 `_inflight[key]` 后立即释放 `_lock`，让慢启动（子进程 Popen / workerd 握手）在锁外进行。
                    _refuse_if_mutating(want_python)
                    if why:
                        cause = _REBUILD_REASON_CODES.get(why, "other")
                        old_w = w
                        _workers.pop(key, None)
                    pending = _PendingSpawn(
                        key=key,
                        entry=entry,
                        python=want_python,
                        background=background,
                        base=str(
                            _worker_base(
                                figures_dir,
                                script_name,
                                artifact_source,
                                run,
                                write_roots,
                                **({"task": task} if task else {}),
                            )
                        ),
                    )
                    _inflight[key] = pending
        if wait_inflight is not None:
            with _seg("pool_wait_ms"):
                wait_inflight.event.wait()
            if wait_inflight.invalidated:
                if wait_inflight.waiter_retry:
                    invalidation_retries += 1
                    if invalidation_retries <= 3:
                        continue
                if wait_inflight.error is not None:
                    raise wait_inflight.error
                raise WorkerError("旧渲染会话在启动期间已被作废或关闭，请重试", code="session_dead")
            err = wait_inflight.error
            compatible = wait_inflight.entry == entry and same_python(
                wait_inflight.python, want_python
            )
            if err is not None and compatible:
                raise err
            continue
        if wait_obsolete is not None:
            with _seg("pool_wait_ms"):
                wait_obsolete.event.wait()
            continue
        if wait_slot_seq is not None:
            with _seg("pool_wait_ms"):
                _wait_for_spawn_slot(wait_slot_seq)
            continue
        assert pending is not None
        # ---- 池锁外执行旧会话关停与 `_new_worker()`，任何退出路径都清理占位并通知名额等待者 ----
        try:
            if old_w is not None:
                LOG.warning(
                    "worker %s，重建: %s", logsafe.known(why, _REBUILD_REASONS), script_name
                )
                try:
                    closed = old_w.shutdown() is not False
                except BaseException as exc:
                    with _lock:
                        _remember_retirements([(key, old_w)])
                        _finish_inflight_locked(key, pending, error=exc, close_confirmed=False)
                    raise
                if not closed:
                    err = WorkerError("旧渲染会话尚未确认关闭，请重试", code="session_dead")
                    with _lock:
                        _remember_retirements([(key, old_w)])
                        _finish_inflight_locked(key, pending, error=err, close_confirmed=False)
                    raise err
                old_w = None
                with _lock:
                    stale_before_spawn = pending.invalidated
                if stale_before_spawn:
                    err = WorkerError(
                        "旧渲染会话在启动期间已被作废或关闭，请重试", code="session_dead"
                    )
                    with _lock:
                        if is_mutating(want_python):
                            pending.waiter_retry = False
                        retry_initiator = pending.waiter_retry
                        _finish_inflight_locked(key, pending, error=err, close_confirmed=True)
                    if retry_initiator:
                        invalidation_retries += 1
                        if invalidation_retries <= 3:
                            continue
                    raise err
            context = {"artifact_source": artifact_source} if artifact_source is not None else {}
            if task is not None:
                context["task"] = task
            if run is not None:
                context["run"] = run
            if write_roots is not None:
                context["write_roots"] = write_roots
            # 锁外预热之后 Conda 环境被改了（conda install / 改 activate.d）：构造函数里的激活缓存没命中。
            # 不在起会话里跑捕获（最长 60s）——`no_capture` 让它抛 `CaptureDeferred`，退出占位重新预热再来；
            # 检查与使用是同一次查找，中间没有窗口
            try:
                # 项目一直在变：这次直接读原项目
                with launcher_mod.no_capture(), projectreplica.paused(stale_copies >= 2):
                    w = _new_worker(script_name, figures_dir, entry, pinned=pin, **context)
            except BaseException as exc:
                # 构造途中的各道门（解释器解析、依赖门）会把激活失败转成各自的错误码；只要根因是“缓存
                # 没命中”（`CaptureDeferred` 在异常链上），就不是结论——退出占位重新预热再来；
                # 但若期间已收到终态取消 / 关停 / 装包租约，绝不能无视 `waiter_retry=False` 复活新会话。
                if isinstance(exc, Exception) and launcher_mod.is_capture_deferred(exc):
                    with _lock:
                        if is_mutating(want_python):
                            pending.waiter_retry = False
                            err = WorkerError(
                                "这个 Python 环境正在安装依赖，请稍候再试。",
                                code=ENVIRONMENT_MUTATING,
                            )
                            _finish_inflight_locked(key, pending, error=err, close_confirmed=True)
                            deferred_action = ("raise", err)
                        elif pending.invalidated:
                            err = WorkerError(
                                "旧渲染会话在启动期间已被作废或关闭，请重试", code="session_dead"
                            )
                            retry_initiator = pending.waiter_retry
                            _finish_inflight_locked(key, pending, error=err, close_confirmed=True)
                            deferred_action = (
                                ("retry_invalidated", err) if retry_initiator else ("raise", err)
                            )
                        else:
                            rewarms += 1
                            if rewarms > 3:
                                err = _launcher_error(
                                    launcher_mod.LauncherUnavailable(
                                        "这个 Conda 环境在起会话前反复被修改；请等它稳定后再试"
                                    )
                                )
                                _finish_inflight_locked(key, pending, error=err)
                                deferred_action = ("raise_from_none", err)
                            else:
                                _finish_inflight_locked(key, pending)
                                deferred_action = ("retry_rewarm", None)
                    kind, deferred_err = deferred_action
                    if kind == "raise":
                        raise deferred_err
                    if kind == "raise_from_none":
                        raise deferred_err from None
                    if kind == "retry_invalidated":
                        invalidation_retries += 1
                        if invalidation_retries <= 3:
                            continue
                        raise deferred_err
                    continue
                with _lock:
                    _finish_inflight_locked(key, pending, error=exc)
                raise
            if pin is not None and not pin.matches(getattr(w, "python", pin.python)):
                # 会话构造时解析到的不是这次检测钉下的那一个（记录在两次解析之间被换了 / 环境被重建）：
                # 不替用户悄悄换解释器——收掉这条刚起的会话，按 `environment_changed` 让调用方重新准备
                with _lock:
                    _remember_retirements([(key, w)])
                confirmed = _close_obsolete_worker(key, w, force=False)
                with _lock:
                    _finish_inflight_locked(key, pending, close_confirmed=confirmed)
                raise WorkerError(
                    "这个项目的解释器在检测之后变了，请重新准备再运行。",
                    code=ENVIRONMENT_CHANGED,
                )
            replica = getattr(w, "replica", None)
            if replica is not None and not replica.is_current():
                # 复制完到现在项目又变了；监视器的作废只认已知输入，头一次运行时还没有，所以这里自己核一遍
                with _lock:
                    _remember_retirements([(key, w)])
                confirmed = _close_obsolete_worker(key, w, force=False)
                with _lock:
                    _finish_inflight_locked(key, pending, close_confirmed=confirmed)
                stale_copies += 1
                continue
            obsolete_reason: tuple[str, bool] | None = None
            with _pool_lock():
                mutating_now = is_mutating(getattr(w, "python", want_python))
                if pending.invalidated or mutating_now:
                    # 启动期间收到了作废 / 关停 / 强制取消或环境进入装包租约：
                    # 绝不放进 `_workers`，先在锁内登记退役屏障，再到锁外立即关闭。
                    _remember_retirements([(key, w)])
                    try:
                        w._retiring = True
                    except AttributeError:
                        pass
                    if mutating_now:
                        pending.waiter_retry = False
                    obsolete_reason = (
                        (ENVIRONMENT_MUTATING, False)
                        if mutating_now
                        else ("session_dead", pending.invalidate_force)
                    )
                else:
                    _workers[key] = w
                    created = True
                    w._background_only = background
                    evicted = _finalize_acquire_locked(
                        key, w, cap=cap, background=background, created=True
                    )
                    _finish_inflight_locked(key, pending, worker=w)
            if obsolete_reason is not None:
                code, force_close = obsolete_reason
                confirmed = _close_obsolete_worker(key, w, force=force_close)
                err = (
                    WorkerError(
                        "这个 Python 环境正在安装依赖，请稍候再试。", code=ENVIRONMENT_MUTATING
                    )
                    if code == ENVIRONMENT_MUTATING
                    else WorkerError(
                        "旧渲染会话在启动期间已被作废或关闭，请重试", code="session_dead"
                    )
                )
                with _lock:
                    if (
                        code != "session_dead"
                        or not confirmed
                        or is_mutating(getattr(w, "python", want_python))
                    ):
                        pending.waiter_retry = False
                    retry_initiator = pending.waiter_retry
                    _finish_inflight_locked(key, pending, error=err, close_confirmed=confirmed)
                if retry_initiator:
                    invalidation_retries += 1
                    if invalidation_retries <= 3:
                        continue
                raise err
            break
        finally:
            # 兜底：保证任何意外退出都不会把占位留在 `_inflight`/`_obsolete_inflight` 或饿死等待者
            if not pending.event.is_set():
                with _lock:
                    _finish_inflight_locked(key, pending)
            _notify_spawn_slot()
    if not evicted:
        segments.pop("evict_ms", None)  # 没淘汰就不是这一段：热路径上不出现
    _record_health(created=created, evicted=evicted, cause=cause, segments=segments)
    if created:  # 出锁再清：prune 要遍历磁盘，不能占着 _lock
        _schedule_prune()
    _last_acquired.result = (w, created)
    return w, created


#: 本线程最近一次 `acquire()` 的结果 `(worker, created)`（T09b）。只经 `get()` 取会话的老入口（`build()`、试运行）
#: 据此在**同一线程**、取到之后立刻问「这条是不是我建的」——不拿 `peek()` 的快照去猜（两个调用方都会以为是自己）。
_last_acquired = threading.local()


def _is_leased(worker) -> bool:
    """调用方刚取到这条会话、还没发第一条请求（`ACQUIRE_LEASE` 内），或正握着它在用（`hold()`）：LRU 淘汰先放过它。"""
    return (
        getattr(worker, "_holds", 0) > 0 or getattr(worker, "_lease_until", 0.0) > time.monotonic()
    )


def _is_fence_holder(worker) -> bool:
    """围栏占位：强制关闭未确认（`_fenced`）或另一线程正在关（`_closing`）。表里有它，键就不是空的。"""
    return getattr(worker, "_fenced", False) is True or getattr(worker, "_closing", False) is True


def was_retired(worker) -> bool:
    """这个会话是不是被池自己收掉的（作废 / 项目级关停 / 淘汰），而不是进程自己没了。"""
    return bool(getattr(worker, "_retired", False) or getattr(worker, "_evicted", False))


def _detach_for_retirement(keys) -> list:
    """（须持 `_lock`）收 `keys` 里要优雅关停的 worker，返回 `(key, worker)`。

    - 普通句柄：摘出表。
    - 围栏占位（强制关闭未确认，`_fenced`）：**留在表里**——摘空会让下一次 `acquire` 按同一规格重开，workerd 按
      by_hash 去重到仍在跑的旧会话（Codex #1177 r4310523510）。但仍返回它：关闭确认（优雅关停或 acquire 的重试）
      后由 `_forget_retirement` 连表里的占位一起摘。
    - 另一线程**正在强制关闭**（`_closing`）的：不碰，`force_cancel` 占着表里的位置等关闭结果。

    调用方紧接着 `_remember_retirements` 并异步 `_shutdown_retired`。未确认的关闭归 `_pending_retirements`
    这一本账；`_fenced` 只是句柄上的标记，不是第二套状态。"""
    victims = []
    for k in keys:
        w = _workers.get(k)
        if w is None or getattr(w, "_closing", False) is True:
            continue
        if not is_fenced(w):
            del _workers[k]
        w._retiring = True  # 在同一把锁里立：等名额的人看见它就知道「正在收尾」，`_shutdown_retired` 收完才放下
        w._retired = True  # 不随收尾完成放下：调用方据此换一个会话重取（`was_retired`）
        w.__dict__.pop("render_memo", None)  # 会话没了，一键排版的渲染记忆当场放掉
        victims.append((k, w))
    return victims


def is_fenced(worker) -> bool:
    """这条会话的强制关闭未被确认（`force_kill()` 回过 False）——必须先重试关闭才能换新。"""
    return getattr(worker, "_fenced", False) is True


def acquired_here(worker) -> bool | None:
    """本线程最近一次 `acquire()` 取到的若就是 `worker`：回那一次的 `created`；否则（会话不是经池取的——测试替身、
    别的线程取的）回 None = 说不清。调用方对 None 按旧语义处理，不当成「别人的」。"""
    last = getattr(_last_acquired, "result", None)
    if last is None or last[0] is not worker:
        return None
    return bool(last[1])


def _refuse_if_mutating(python: str) -> None:
    if is_mutating(python):
        # 这个环境的 site-packages 正在被写。**不起新会话**——半装完的包
        # import 到一半是最难解释的一档失败（有时成功、有时缺一个子模块）。
        raise WorkerError("这个 Python 环境正在安装依赖，请稍候再试。", code=ENVIRONMENT_MUTATING)


def _reusable(key: tuple[str, ...], entry: str, want_python: str) -> bool:
    """池里这条会话此刻能不能直接复用（与 `acquire()` 锁内的重建判据同一组条件）。只是一次窥视：
    复用的会话不需要重新决定环境；判错了（窥视之后它死了）`acquire()` 在锁内发现，出锁补上决定再来一遍。

    走 `_pool_lock()`：别的线程正持锁起会话时，有环境决定器的取会话**先堵在这里**——不计进
    `pool_wait_ms` 的话，等走到 `_acquire` 里那次计时的拿锁时争用早散了，分段显示约 0 而
    `worker_get_ms` 很长（Codex #1637 P2）。不在 `acquire()` 里调时 `_seg` 什么都不做。"""
    with _pool_lock():
        w = _workers.get(key)
        return (
            w is not None
            and w.alive()
            and w.entry == entry
            and same_python(w.python, want_python)
            and not generation_stale(w)
            and _remap_current(w, key[0])
        )


def _aliases_current(worker, figures_dir, script_name: str) -> bool:
    """会话起的时候带的图名别名表还是不是注册表此刻的（ADR 0162；没有 spec 的替身不拦）。"""
    spec = getattr(worker, "spec", None)
    if spec is None or getattr(worker, "task_kind", None) is not None:
        return True
    return tuple(spec.stem_aliases) == registry.stem_aliases_for(figures_dir, script_name)


def _remap_current(worker, figures_dir) -> bool:
    """会话起的时候取的改指表代次还是不是此刻的（没带代次的替身不拦）。"""
    gen = getattr(worker, "remap_generation", None)
    return gen is None or gen == inputremap.generation(figures_dir)


#: 自动切换被重试上限挡下时的 code（不是失败，是「这一轮已经切过了」）。
PROJECT_ENV_ALREADY_ATTEMPTED = "project_env_already_attempted"


def should_try_project_env(exc) -> bool:
    """这个错误值不值得为它换个环境重跑——**判据的唯一出处**。

    只有能通过环境补齐的 `missing_dependency`。平台专属标准库缺失时换环境无效。
    脚本自己的 `ValueError` / `TypeError` /
    `FileNotFoundError` 换个解释器一样错：为它们切环境既要多跑一遍脚本，
    又把真正的代码错误伪装成了环境问题（用户于是去折腾环境，而 bug 在第 12 行）。

    `pool.build()` 与 `app._switched_to_project_env()` 都是它的消费者。两处
    各写一份 `exc.code == …` 的话，其中一处迟早会放宽，而只有另一处有用例
    看着——门禁抽掉不红正是这么来的。
    """
    return (
        getattr(exc, "code", "") == "missing_dependency"
        and getattr(exc, "install_route", "") != INSTALL_ROUTE_PLATFORM
    )


def try_project_env(figures_dir: str, script_name: str, module: str) -> dict:
    """内置环境缺 `module` 时，改用这个项目自己的 `.venv`（成功则作废旧会话）；项目里没有 venv 时，
    改用这台机器上已有、装着它的健康解释器（ADR 0107：无提示自动采用，判据见 `_adopt_system_interpreter`）。

    回 `projectenv.resolve_for_missing_dependency` 的结构，成功时已经：
    记住决策（项目级，不写全局设置）→ 作废该脚本的旧 worker。调用方只需
    重新 `get()` 一次，新会话就是用项目解释器起的。

    **一次 build 最多自动切一次**（`projectenv.mark_attempted`）：没有这条，
    「内置缺包 → 切 venv → venv 也缺 → 切回内置」会来回打转，用户看到的是
    界面卡在「正在运行」而后台在反复起 Python。用户手动重试走
    `projectenv.reset_cache()`，可以重新来一轮。
    """
    if not module or not projectenv.valid_module_name(module):
        # 认不出缺的是哪个包（或名字不合形状）就没有可验证的目标：
        # 找到一个 .venv 也无从判断它到底解不解决问题，不切。
        return {"ok": False, "code": projectenv.ERROR_NOT_FOUND, "module": module}
    if not projectenv.mark_attempted(figures_dir, script_name):
        return {"ok": False, "code": PROJECT_ENV_ALREADY_ATTEMPTED, "module": module}
    # 报缺包的那个解释器：第二层体检时跳过它——它就是失败的起点。
    try:
        failing = resolve_worker_python(figures_dir, script=script_name)[0]
    except WorkerError:
        failing = ""
    outcome = projectenv.resolve_for_missing_dependency(
        figures_dir,
        script_name,
        module,
        system_candidates=system_python_candidates(),
        exclude_python=failing,
    )
    if not outcome.get("ok"):
        adopted = _adopt_system_interpreter(figures_dir, script_name, module, outcome)
        if adopted is not None:
            return adopted
        system = outcome.get("system") or []
        found = projectenv.healthy_system_candidate(system)
        LOG.info(
            "项目环境自动接手失败（%s）: %s（体检了 %d 个系统解释器%s）",
            outcome.get("code"),
            script_name,
            len(system),
            f"，{found['python']} 可用、等用户确认" if found else "",
        )
        return outcome
    python = outcome["python"]
    if not projectenv.silent_adoption_enabled():
        # 确认模式（ADR 0114）：项目 venv 体检通过、缺的包也在里面——这是**建议**，不是决定。体检是这次
        # 运行缺包触发的有界检查（上面的 `mark_attempted` 一次一对），采用是用户在修复卡片上点的那一下
        # （`PATCH /api/engine/environment`），之后才进项目设置
        return {
            **outcome,
            "ok": False,
            "code": projectenv.ERROR_CONFIRMATION_REQUIRED,
            "recommended": {
                "python": python,
                "venv": outcome.get("venv", ""),
                # 是为哪个脚本发现的：脚本在子目录时 venv 也许在子目录里，采用端点要照同一个脚本重新枚举候选，
                # 不带它就从项目根找、报 `environment_candidate_gone`（Codex 评 #911 补审 P1）
                "script": script_name,
                "id": projectenv.env_id(python),
                "generation": projectenv.environment_generation(python),
                "health": outcome.get("health"),
            },
        }
    if is_mutating(python):
        return {**outcome, "ok": False, "code": ENVIRONMENT_MUTATING}
    # 现场再体检 + 提交整段占住这个 venv（`envlease.inspecting`，与系统解释器那一支、手动采用同一条）：
    # 上面的 `is_mutating` 只是过滤，体检之后别的项目开始往这个 venv 装包的话，决定落地后会话就起在装包中的
    # 环境上。装包在跑 = 不接手；占到之后装包被拒。租约内只调体检与写项目设置，不会回头要安装租约
    try:
        with envlease.inspecting(python):
            health = projectenv.probe_environment(python, module)
            if not health.get("ok"):
                return {
                    **outcome,
                    "ok": False,
                    "code": health.get("code", projectenv.ERROR_UNUSABLE),
                    "health": health,
                }
            outcome = {**outcome, "health": {**health, "venv": outcome.get("venv", "")}}
            projectenv.remember(
                figures_dir,
                python,
                automatic=True,
                trigger=projectenv.TRIGGER_MISSING_DEPENDENCY,
                module=module,
                health=outcome["health"],
            )
    except envlease.EnvironmentBusy as busy:
        return {**outcome, "ok": False, "code": busy.code}
    # 刚刚整套体检过（比 `_has_matplotlib` 严得多），不必再验一遍。
    note_project_python_ok(python)
    invalidate(script_name, figures_dir)
    LOG.info("项目环境自动接手: %s → %s（缺 %s）", script_name, python, module)
    return outcome


def _adopt_system_interpreter(
    figures_dir: str, script_name: str, module: str, outcome: dict
) -> dict | None:
    """项目 venv 那一层没接手成之后：体检表里第一个健康的系统解释器合格，就**无提示**采用它（ADR 0107 §一）。

    回成功形状（`ok=True`，`adopted="system"`）或 None（不采用——`outcome` 原样交给修复面板，ADR 0044）。
    与项目 venv 那一层同一套机制：`remember(automatic=True, trigger=missing_dependency)` → 登记体检结论 →
    作废旧会话，调用方重取一次会话就是新解释器；防循环的是调用方已经登记过的 `mark_attempted`。

    六道判据，缺一不采用：

    1. 开关没关（`projectenv.auto_adoption_off()`，与跑前的门同一个）；
    2. 项目里**没有** venv（`project_env_not_found`）：有 venv 而它缺包 / 不合格时，那是用户为这个项目备的环境，
       缺包该装进它（ADR 0079 §四），不绕过它去换一个项目外的解释器；
    3. 候选合格（`projectenv.auto_adoptable_system_candidate`：第一个健康者、支持档、那个包确实 import 得到）；
    4. 此刻的解释器是机器替用户挑的（`machine_chosen_interpreter`；项目记录那一半在写入锁里再判一次）；
    5. 那个环境此刻没有正在被改动（`is_mutating`：体检读的可能是装了一半的 site-packages）；
    6. 现场再体检一次仍合格（`projectenv.reprobe_system_candidate`：体检表可能是进程内缓存里的旧观测）。
    """
    if projectenv.auto_adoption_off() or not projectenv.silent_adoption_enabled():
        return None
    if outcome.get("code") != projectenv.ERROR_NOT_FOUND:
        return None
    found = projectenv.auto_adoptable_system_candidate(outcome.get("system"))
    if found is None or not machine_chosen_interpreter(figures_dir):
        return None
    python = found["python"]
    if is_mutating(python):
        return None
    # 体检表可能来自进程内缓存（不带环境指纹）：采用之前对选中的这一个现场再体检一次，仍合格才采用。
    # 现场体检 + 提交整段占住目标环境（`envlease.inspecting`，与手动采用同一条）：上面的 `is_mutating` 只是
    # 过滤，过滤之后别的项目开始往这个环境装包的话，决定落地后会话就起在装包中的环境上。装包在跑 = 不采用；
    # 占到之后装包被拒。租约内只调体检与写项目设置，不会回头要安装租约
    try:
        with envlease.inspecting(python):
            found = projectenv.auto_adoptable_system_candidate(
                [projectenv.reprobe_system_candidate(found, module)]
            )
            if found is None:
                return None
            saved = projectenv.remember(
                figures_dir,
                python,
                automatic=True,
                trigger=projectenv.TRIGGER_MISSING_DEPENDENCY,
                module=module,
                health=found,
                only_if=projectenv.record_allows_auto_adopt,
            )
    except envlease.EnvironmentBusy:
        return None
    if not saved:
        return None
    note_project_python_ok(python)
    invalidate(script_name, figures_dir)
    LOG.info("缺包：自动采用这台机器上已有的解释器 %s（%s，缺 %s）", python, script_name, module)
    return {**outcome, "ok": True, "python": python, "health": found, "adopted": SOURCE_SYSTEM}


def machine_chosen_interpreter(figures_dir: str | Path) -> bool:
    """此刻这个项目的解释器是不是**机器替用户挑的**——自动换解释器的前提（ADR 0079 §四 / ADR 0107）。

    反面（一个都不碰）：环境变量 / 设置里的全局显式选择（它们压过项目级决策，换了也不生效）、用户为本项目
    挑过的（`automatic=False`）、明确选回默认链条的（`mode=default`）。只读设置与 `stat`，不起子进程。
    跑前的门（`deprepair._auto_adopt_allowed`）与运行后缺包的接手共用这一份。
    """
    if explicit_worker_python():
        return False
    configured = config.worker_python()
    if configured and _configured_source(configured) != SOURCE_MANAGED:
        return False
    return projectenv.record_allows_auto_adopt(projectenv.remembered_record(figures_dir))


def user_interpreter_in_effect(figures_dir: str | Path) -> bool:
    """这个项目此刻生效的是不是**用户自己的 Python**：项目级决策指向一个项目之外、又不归 Tavotto 管的
    解释器（`remembered_source() == system`——缺包时自动采用的、用户在渲染环境里为项目挑的、跑前的门
    改用的 Conda / pyenv 环境），且没有全局显式选择压过它。

    这是「未决定时工作目录默认用脚本目录」的判据（ADR 0107 §二，`workdir.mode_for` 的消费者）。内置 runtime、
    受管环境、项目自带的 venv、全局显式选择都不算。只读设置与 `stat`，不起子进程（环境状态 API 也读它）。
    """
    if explicit_worker_python():
        return False
    configured = config.worker_python()
    if configured and _configured_source(configured) != SOURCE_MANAGED:
        return False
    record = projectenv.remembered_record(figures_dir)
    if not record or record.get("mode") == projectenv.MODE_DEFAULT_CHAIN:
        return False
    if not record.get("exists"):
        return False
    return remembered_source(figures_dir, record["path"]) == SOURCE_SYSTEM


# workdir 的「未决定时默认用脚本目录」要问这一条；它不反向 import pool（会成环），由这里登记过去。
workdir.register_user_interpreter_probe(user_interpreter_in_effect)


def build(
    script_name: str,
    figures_dir: str,
    entry: str,
    *,
    allow_project_env: bool = True,
    before_build=None,
    run=None,
    write_roots=None,
):
    """取会话并确保脚本已 build——**带一次项目环境自动 fallback**。

    回 `(worker, build 响应)`。所有会真正跑用户脚本的入口都该走这里，而不是
    自己 `get()` + `ensure_built()`：自动 fallback 只有一份实现，漏掉一个入口
    就是「素材库里能打开、CLI 打不开」这类两个入口两个答案的老问题。

    只有 `missing_dependency` 触发 fallback。`ValueError` / `TypeError` /
    `FileNotFoundError` 这些是用户代码自己的问题，换个解释器一样错——为它们
    切环境等于把真正的代码错误伪装成环境问题，而且要多跑一遍脚本。

    fallback 没成功时，把结构化结果挂在异常的 `project_env` 上再抛出去，
    上层据此渲染恢复引导（找不到 venv / venv 也缺这个包 / 没有 matplotlib /
    Python 版本不支持），而不是干甩一段 traceback。

    `before_build(worker)` 在每次取到会话后、执行前调用（包括自动 fallback）；
    调用方可据此拒绝在会话取得期间已取消的作业。

    会话经 **`get()`** 取（不是 `acquire()`）：老调用方与用例只认这一个名字来
    替换会话（monkeypatch `pool.get`），改走别的入口它们会静默拿到真池。
    """
    context = {"run": run} if run is not None else {}
    if write_roots is not None:
        context["write_roots"] = write_roots
    worker, resp, _created = _build_with(
        lambda: (get(script_name, figures_dir, entry, **context), False),
        script_name,
        figures_dir,
        allow_project_env=allow_project_env,
        before_build=before_build,
    )
    return worker, resp


def _ensure_built_with(worker, input_declaration):
    """没有计划冻结的声明选择时照旧无参调用 `ensure_built()`：只有带声明的分派才把选择传下去，
    其余 worker 形状（含只实现无参 `ensure_built` 的替身）调用不变。"""
    if input_declaration is None:
        return worker.ensure_built()
    return worker.ensure_built(input_declaration=input_declaration)


def _require_current_declaration(worker, expected) -> None:
    """FO-007 在取到会话时的**快失败**：计划冻结的声明选择必须仍是存储此刻的选择，
    一眼就能看见的过期不排队 build。权威核对在 build 请求的载荷构造里——
    `payload_for(expected_selection=...)` 用同一次存储读既核又拼（Codex #1925 P2），
    检查与出门之间不存在第二次读。读不了的存储降级成「观察到没有声明」
    （`declaredinputs.current_selection`），与计划侧同一口径。"""
    if not isinstance(expected, dict) or set(expected) != {"scope", "revision"}:
        raise WorkerError("Invalid expected input declaration.", code="bad_request")
    from . import declaredinputs

    current = declaredinputs.current_selection(worker)
    if current["scope"] != expected["scope"] or current["revision"] != expected["revision"]:
        raise WorkerError(
            "输入声明在检查之后变了，这份计划作废；请重新检查",
            code="preparation_plan_stale",
        )


def build_owned(
    script_name: str,
    figures_dir: str,
    entry: str,
    *,
    allow_project_env: bool = True,
    before_retry=None,
    run=None,
    on_acquired=None,
    pinned: EnvironmentDecision | None = None,
    input_declaration_state: dict | None = None,
):
    """`build()` + 所有权：回 `(worker, build 响应, created)`。

    `created` 来自 `acquire()`（池里那把锁），两次取会话（自动切环境重试）任一次建了
    会话就算这次调用的。准备接口据此决定取消时能不能关这条会话（ADR 0053 §四）。
    再来一次 `build_owned()` 只是一次往返：worker 侧对已 build 的会话早返回，用户脚本
    不重跑（`test_worker_runtime_report` 用脚本自己的副作用计数钉着）。

    `before_retry()`：缺包后自动接手成功、**第二次执行之前**调一次；就地吸收换过计划时
    回**重冻结的声明选择**，重跑腿的核对与 build 载荷吃它（见 `_build_with`）。

    `on_acquired(worker, created)`：每次取到会话、**执行之前**调一次（T09）——调用方据此在 build 还在跑的时候就
    知道「这条是不是我建的」，取消可以当场只关自己建的那条，不必等 build 返回。

    `input_declaration_state`：计划冻结的精确声明选择（scope + revision）。每次取到会话
    先按 `_require_current_declaration` 快失败一次（核对在 `_build_with` 里，取会话之后、
    执行之前）；权威核对随请求下传到 build 载荷的构造处——`payload_for(
    expected_selection=...)` 在同一次存储读里核对并拼装，检查与出门之间没有第二次读
    （Codex #1925 P2）。带它的调用方（准备接口）在计划期的 stale 检查与这次分派之间隔着
    取会话 / 退会话，竞态窗口在这里收口。
    """
    context = {"run": run} if run is not None else {}
    first = [True]

    def take():
        # 钉只用于第一次取：缺包后自动接手换了解释器的第二次，要的正是新决策（那条路由 `before_retry` 核计划）
        use = pinned if first[0] else None
        first[0] = False
        worker, created = acquire(
            script_name, figures_dir, entry, **context, **({"pinned": use} if use else {})
        )
        if on_acquired is not None:
            on_acquired(worker, created)
        return worker, created

    return _build_with(
        take,
        script_name,
        figures_dir,
        allow_project_env=allow_project_env,
        before_retry=before_retry,
        # 计划冻结的选择一路带到 build 请求的载荷构造：那里在同一份存储读里核对，
        # 检查与出门之间不再有第二次读（Codex #1925 P2）。
        input_declaration=input_declaration_state,
    )


def _build_with(
    take,
    script_name: str,
    figures_dir: str,
    *,
    allow_project_env: bool,
    before_retry=None,
    before_build=None,
    adopt_script_dir: bool = True,
    input_declaration: dict | None = None,
):
    """`build` / `build_owned` 共用的编排：`take()` 回 `(worker, created)`。

    沙盒里跑完、运行时证据说数据只在脚本目录里（失败 / 没出图带 `workdir_hint`，或成功但 glob 回空；成功却一张图都没出时各种探路落空都算）且项目没决定过
    工作目录：静默改在脚本目录里重跑一次（ADR 0047 修订，`_adopt_script_dir`），之后的结局就是那一次的结局。

    `before_retry()`：自动接手换了项目的解释器决策——连同它派生的工作目录默认（用户自己的 Python →
    脚本目录，ADR 0107 §二）——之后、第二次执行之前调一次。按计划执行的调用方（准备接口）在这里核
    计划记下的授权还成不成立，不成立就抛出：不在计划没写过的 cwd 里重跑（Codex #713 P1）。就地吸收
    换过计划时回**重冻结的声明选择**（`{scope, revision}`）：重跑腿的核对与 build 载荷都吃它，分派
    与回执挂的计划才一致（Codex #1925 P2-b）；回 None = 沿用原选择。

    `input_declaration`：计划冻结的精确声明选择，每次取到会话先核一次、原样带进每一次
    `ensure_built`——build 请求的载荷构造在同一份存储读里核对它（Codex #1925 P2），检查与出门
    之间没有第二次读。"""
    worker, created = take()
    if input_declaration is not None:
        _require_current_declaration(worker, input_declaration)
    if before_build is not None:
        before_build(worker)
    try:
        resp = _ensure_built_with(worker, input_declaration)
    except WorkerError as exc:
        if adopt_script_dir and _adopt_script_dir(figures_dir, getattr(exc, "workdir_hint", None)):
            return _rebuild_in_script_dir(
                take,
                script_name,
                figures_dir,
                created,
                allow_project_env,
                before_retry,
                before_build,
                input_declaration,
            )
        if not allow_project_env or not should_try_project_env(exc):
            raise
        outcome = try_project_env(figures_dir, script_name, exc.module)
        if not outcome.get("ok"):
            exc.project_env = outcome
            raise
    else:
        # build 成功但沙盒里 glob 回空、脚本目录里有文件：画出来的多半是一张没数据的图（#1254），同样换目录重跑
        hint = (
            workdir_hint_of_build(worker, captured=_captured_any(resp))
            if adopt_script_dir
            else None
        )
        if hint is not None and _adopt_script_dir(figures_dir, hint):
            return _rebuild_in_script_dir(
                take,
                script_name,
                figures_dir,
                created,
                allow_project_env,
                before_retry,
                before_build,
                input_declaration,
            )
        return worker, resp, created
    replacement = before_retry() if before_retry is not None else None
    if replacement is not None:
        input_declaration = replacement
    worker, created_again = take()
    if input_declaration is not None:
        _require_current_declaration(worker, input_declaration)
    if before_build is not None:
        before_build(worker)
    return (
        worker,
        _ensure_built_with(worker, input_declaration),
        created or created_again,
    )


def _captured_any(resp) -> bool:
    """build 响应里有没有捕获到图；读不出来按「有」——只在明确一张都没有时才放宽证据种类。"""
    if not isinstance(resp, dict) or "stems" not in resp:
        return True
    return bool(resp.get("stems"))


def _adopt_script_dir(figures_dir: str, hint) -> bool:
    """运行时证据说数据只在脚本目录里（`hint` 是 `workdir.probe_hint` 的载荷）且项目没决定过工作目录 →
    记下证据、关掉这个项目的会话（cwd 是 spawn 时定的，别的脚本的热会话也端着沙盒，写回重放要与热态同一个 cwd），
    回 True。护栏全在 `workdir.adopt_runtime_evidence`（ADR 0047 修订）。"""
    if not workdir.adopt_runtime_evidence(figures_dir, hint):
        return False
    LOG.info("运行时证据：数据在脚本目录里，项目改在脚本目录里运行并重跑一次（%s）", figures_dir)
    shutdown_all(figures_dir)
    return True


def _rebuild_in_script_dir(
    take,
    script_name,
    figures_dir,
    created,
    allow_project_env,
    before_retry,
    before_build,
    input_declaration=None,
):
    """换到脚本目录之后的那一次重跑：与缺包自动接手同一个顺序（先 `before_retry` 核计划，再取会话）。
    重跑本身仍可走缺包自动接手；不会再换一次目录（模式已不是沙盒，`probe_hint` 不再给证据，另外显式关掉）。
    `before_retry` 交回的重冻结声明选择（就地吸收换计划时）替换这份重跑腿的核对与 build 载荷
    （Codex #1925 P2-b）——新档的 scope 是 worker 真实的 scope，两侧都观察到缺席的重跑照常进行。"""
    replacement = before_retry() if before_retry is not None else None
    if replacement is not None:
        input_declaration = replacement
    worker, resp, created_again = _build_with(
        take,
        script_name,
        figures_dir,
        allow_project_env=allow_project_env,
        before_retry=before_retry,
        before_build=before_build,
        adopt_script_dir=False,
        input_declaration=input_declaration,
    )
    return worker, resp, created or created_again


def _remember_retirements(victims) -> None:
    """Called under _lock, atomically with detaching the original instances."""
    for key, worker in victims:
        if (
            isinstance(worker, WorkerdWorker)
            or callable(getattr(worker, "_terminate_and_reap", None))
            or getattr(worker, "_fenced", False) is True
        ):
            pending = _pending_retirements.setdefault(key, [])
            if not any(old is worker for old in pending):
                pending.append(worker)


def _forget_retirement(key, worker) -> None:
    """关闭已确认：销账，并把留在表里的围栏占位一起摘掉（键这才算空出来）。"""
    with _lock:
        _forget_retirement_locked(key, worker)
        if _workers.get(key) is worker and getattr(worker, "_closing", False) is not True:
            del _workers[key]
            if hasattr(worker, "_fenced"):
                worker._fenced = False


def _forget_retirement_locked(key, worker) -> None:
    """Remove only this confirmed handle while the caller owns _lock."""
    pending = _pending_retirements.get(key, ())
    kept = [old for old in pending if old is not worker]
    if kept:
        _pending_retirements[key] = kept
    else:
        _pending_retirements.pop(key, None)


def _shutdown_retired(key, worker) -> None:
    try:
        try:
            confirmed = worker.shutdown() is True
        except Exception:  # noqa: BLE001 — retain the fence when cleanup itself fails
            LOG.warning("worker 优雅关停失败，保留会话退役屏障: %s", worker.script_name)
            return
        if confirmed:
            _forget_retirement(key, worker)
    finally:
        # 销账之后才算收尾完：被叫醒的 `_acquire` 重数时这条已经不占名额
        with _retire_done:
            worker._retiring = False
            _retire_done.notify_all()


def _wait_for_retirement(workers, deadline: float) -> bool:
    """（不持任何池锁）等 `workers` 里任意一条收尾完 → True；到点 → False。关成没成由调用方回锁里重数。"""
    with _retire_done:
        return _retire_done.wait_for(
            lambda: any(getattr(w, "_retiring", False) is not True for w in workers),
            timeout=max(0.0, deadline - time.monotonic()),
        )


def _confirm_retirements(key, workers) -> None:
    # No pool or watcher lock: another request can keep using an unrelated hot
    # session, and shutdown callbacks may acquire their own bookkeeping locks.
    for worker in workers:
        if worker.force_kill() is False:
            raise WorkerError("无法确认旧渲染会话已关闭，请重试", code="session_dead")
        _forget_retirement(key, worker)


@dataclass(frozen=True)
class WorkerTarget:
    """A notification's original pool instance, never a path-only authority."""

    key: tuple[str, ...]
    worker: object
    generation: int | None


def invalidation_targets(script_name: str | None, figures_dir: str) -> tuple[WorkerTarget, ...]:
    """Bind all run configurations while the observer still owns its baseline."""
    prefix = (_norm_dir(figures_dir), script_name)
    with _lock:
        return tuple(
            WorkerTarget(key, worker, getattr(worker, "generation", None))
            for key, worker in _workers.items()
            if key[0] == prefix[0] and (script_name is None or key[1] == script_name)
        )


def _target_matches(target: WorkerTarget, key: tuple[str, ...], worker) -> bool:
    return (
        target.key == key
        and target.worker is worker
        and target.generation == getattr(worker, "generation", None)
    )


def _key_matches_invalidate(
    k: tuple[str, ...],
    script_name: str,
    figures_dir: str | None,
    run,
    *,
    only_run: bool,
    any_source: bool,
    write_roots,
) -> bool:
    """判定池键 `k` 是否命中 `invalidate()` 的作用域（`_workers` 与 `_inflight` 共用）。"""
    if figures_dir is None:
        return k[1] == script_name
    if only_run and any_source:
        run_seg = f"run:{run.key}" if run is not None else None
        prefix = (_norm_dir(figures_dir), script_name)
        return k[:2] == prefix and (
            run_seg in k[2:]
            if run_seg is not None
            else not any(isinstance(seg, str) and seg.startswith("run:") for seg in k[2:])
        )
    if run is not None or only_run:
        return k == _worker_key(figures_dir, script_name, None, run, **_roots_kw(write_roots))
    return k[:2] == (_norm_dir(figures_dir), script_name)


def invalidate(
    script_name: str,
    figures_dir: str | None = None,
    run=None,
    *,
    only_run: bool = False,
    any_source: bool = False,
    force: bool = False,
    spare_unbuilt: bool = False,
    targets: tuple[WorkerTarget, ...] | None = None,
    preserve: tuple[WorkerTarget, ...] = (),
    write_roots=None,
) -> None:
    """脚本文件变更后作废其会话（下次请求自动重建）。

    不给 figures_dir 就作废所有项目里的同名脚本——watcher 回调走这条路，
    宁可多关一个也不能让某个项目留着过期会话。

    **运行配置（T03）**：不给 `run` = 这个脚本的**全部**变体（脚本变了，每份配置的会话都过期）；
    给了 `run` = 只作废这一份配置的会话（用户重跑 / 试运行某一份参数，不该把同脚本别的参数的热会话顺手杀掉）。
    `only_run=True` 把"这一份"也用在 `run=None` 上：只作废**不带参数**的那条会话（试运行 / 重跑无参数的脚本时，
    同脚本别的配置的热态编辑不该被顺手打断）。
    `any_source=True`（与 `only_run` 连用，用户「停止」用）：同一（项目, 脚本, 运行配置）下**所有所选产物身份**的会话都算——
    来源图 / 已采用图幅的面板渲染带 `artifact_source`，池键多一段产物身份，按 `artifact_source=None` 匹配会漏掉真正在跑的那条。
    运行配置仍严格相等（无参数 = 键里没有 `run:` 段），别的配置的会话不动。
    `force=True` is an explicit rerun: synchronously retire old workers before
    another acquisition can reuse workerd's spawn hash. An unconfirmed supervisor
    close refuses the rerun and retains its handle for a later retirement retry.

    `spare_unbuilt=True`（试运行用）：**还没跑完第一次 build 的活会话不退役**——它是另一个调用方刚取到
    （或正在 build）的会话，还没有任何「旧结果」可言；此刻杀掉，对方的第一条请求就会撞上 `unknown_session`
    （首次运行字体缓存要现建、worker 起得慢时，这个窗口长达十来秒，且调用方是持池锁排队后才进到这里的）。
    调用方随后经 `get()` 拿到同一条会话，等它那次 build 的结果（`owned is False` 的共享会话规则）。
    已 build 完的、build 失败的、已死的仍照常退役——那才是「重跑」要换掉的东西。
    """
    close_parked()
    inflight_hits: list[_PendingSpawn] = []
    with _lock:
        keys = [
            k
            for k in _workers
            if _key_matches_invalidate(
                k,
                script_name,
                figures_dir,
                run,
                only_run=only_run,
                any_source=any_source,
                write_roots=write_roots,
            )
        ]
        if targets is None and not spare_unbuilt:
            # 正在锁外创建的匹配会话立即移入 `_obsolete_inflight` 并标作废：
            # 后续 `acquire()` 不会误收旧占位错误，而是等其关闭后另起新会话；
            # `targets is not None` 只针对指定旧实例；`spare_unbuilt=True` 保留尚未首次 build 的新建会话。
            inflight_hits = _invalidate_inflight_locked(
                lambda k, _p: _key_matches_invalidate(
                    k,
                    script_name,
                    figures_dir,
                    run,
                    only_run=only_run,
                    any_source=any_source,
                    write_roots=write_roots,
                ),
                force=force,
                allow_waiter_retry=not force,
            )
        if targets is not None:
            # Compare and detach under the same lock. An old delayed event must
            # not retire the replacement now occupying its original pool key.
            keys = [
                key
                for key in keys
                if any(_target_matches(target, key, _workers[key]) for target in targets)
            ]
        if preserve and not force:
            keys = [
                key
                for key in keys
                if not any(_target_matches(target, key, _workers[key]) for target in preserve)
            ]
        if spare_unbuilt:
            keys = [key for key in keys if not _awaiting_first_build(_workers[key])]
        if force:
            for key in keys:
                worker = _workers[key]
                if getattr(worker, "_closing", False) is True:
                    raise WorkerError("旧渲染会话正在关闭，请重试", code="session_dead")
                # force_kill bypasses the worker request lock and is bounded.
                # Keep acquisition fenced until workerd has removed by_hash.
                try:
                    if worker.force_kill() is False:
                        raise WorkerError("无法确认旧渲染会话已关闭，请重试", code="session_dead")
                except Exception:
                    # The adapter is already marked dead. Keep ordinary acquire
                    # from reopening its unconfirmed supervisor spawn as well.
                    _remember_retirements([(key, worker)])
                    raise
                _forget_retirement_locked(key, worker)
                _workers.pop(key, None)
            if not inflight_hits:
                return
        else:
            victims = _detach_for_retirement(keys)
            _remember_retirements(victims)
    if force:
        # 锁外等待命中的在飞创建完成收尾（硬杀确认后再返回，保证 workerd by_hash 已清理）
        deadline = time.monotonic() + _SHUTDOWN_JOIN_TIMEOUT
        for pending in inflight_hits:
            remaining = max(0.0, deadline - time.monotonic())
            pending.event.wait(timeout=remaining)
            with _lock:
                if (
                    not pending.event.is_set()
                    or not pending.close_confirmed
                    or pending.key in _pending_retirements
                ):
                    raise WorkerError("无法确认旧渲染会话已关闭，请重试", code="session_dead")
        return
    for key, worker in victims:
        threading.Thread(target=_shutdown_retired, args=(key, worker), daemon=True).start()


def _awaiting_first_build(worker) -> bool:
    """活着、还没有任何一次 build 完成（含正在 build）：它的主人是取到它的那个调用方，不是「旧会话」。"""
    return (
        worker.alive()
        and getattr(worker, "built", True) is False
        and getattr(worker, "build_failed", False) is False
        and not is_fenced(worker)
        and getattr(worker, "_closing", False) is not True
    )


def invalidate_project(
    figures_dir: str | Path, *, targets: tuple[WorkerTarget, ...] | None = None
) -> None:
    """作废**一个项目**的全部会话（共享样式模块变更走这条路）。

    与 `shutdown_all(figures_dir)` 的差别在语义而不在实现：那个是"这个项目
    要关了"，这个是"它们装着的代码过期了，下次请求自动重建"。差别会在日志
    和以后的指标上显出来，别把两件事合成一个函数。

    `_workers` 的键是 `(项目, 脚本)`，所以"只动本项目"是结构性的——
    另一个图库里同名的 `fig1.py` 不会被顺手打掉。
    """
    close_parked(figures_dir)
    target = _norm_dir(figures_dir)
    with _lock:
        keys = [k for k in _workers if k[0] == target]
        if targets is not None:
            keys = [
                key
                for key in keys
                if any(_target_matches(item, key, _workers[key]) for item in targets)
            ]
        else:
            _invalidate_inflight_locked(
                lambda k, _p: k[0] == target,
                force=False,
                allow_waiter_retry=True,
            )
        victims = _detach_for_retirement(keys)
        _remember_retirements(victims)
    for key, worker in victims:
        threading.Thread(target=_shutdown_retired, args=(key, worker), daemon=True).start()


def force_cancel(
    script_name: str,
    figures_dir: str,
    *,
    artifact_source=None,
    expected_worker=None,
    run=None,
    write_roots=None,
) -> bool:
    """当场硬杀该脚本的在跑会话（探测取消的机制面）；返回是否真的杀了。

    与 `invalidate` 的差别：invalidate 的 shutdown 是优雅关停，要抢
    `w.lock`——被一个正在 build 的慢脚本占着时要等到超时才走到 kill，
    「取消」等于没取消。这里直接 `force_kill()`（两条控制面都有：Python
    池是 `proc.kill()`，workerd 是当场关会话），被阻塞在 `request()` 里的
    调用方立刻收到 EOF → WorkerError。

    **并发保证（Codex #1177 r4310498006）**：支持围栏的 worker（Python / workerd）在整个关闭尝试期间
    **留在表里并标为已围栏**——`force_kill()` 可能等到超时，期间键若是空的，并发 `acquire` 会按同一规格
    新开会话（workerd 按 by_hash 去重到仍在跑的旧会话），之后放回的围栏句柄就被静默丢掉。
    占位期间 `acquire` 看到 `_closing` 直接拒绝（`session_dead`），不在池锁里阻塞；确认关闭后才摘表，
    未确认则保持围栏，下一次 `acquire` 有界重试关闭。不带围栏的旧调用替身维持先摘后杀。
    """
    close_parked()
    key = _worker_key(figures_dir, script_name, artifact_source, run, **_roots_kw(write_roots))
    inflight_hits: list[_PendingSpawn] = []
    with _lock:
        w = _workers.get(key)
        if expected_worker is not None and w is not expected_worker:
            return False
        if w is None:
            if expected_worker is None:
                inflight_hits = _invalidate_inflight_locked(
                    lambda k, _p: k == key,
                    force=True,
                    allow_waiter_retry=False,
                )
            if not inflight_hits:
                return False
        else:
            fenceable = hasattr(w, "_fenced")
            if fenceable:
                if getattr(w, "_closing", False):
                    return False  # 另一线程正在关它：此刻没有确认，不报「已杀」
                w._fenced = True  # 关闭进行中 / 未确认：占位不摘，acquire 不得复用也不得重开
                w._closing = True
            else:
                _workers.pop(key, None)
    if w is None:
        # 命中在途启动：锁外同步等待该次启动完成并确认硬杀，仅在确认已关闭时返回 True
        LOG.info("强制取消在途启动 worker 会话: %s", script_name)
        deadline = time.monotonic() + _SHUTDOWN_JOIN_TIMEOUT
        for pending in inflight_hits:
            remaining = max(0.0, deadline - time.monotonic())
            if not pending.event.wait(timeout=remaining):
                LOG.warning("强制取消在途启动超时未确认，会话保持围栏: %s", script_name)
                return False
        with _lock:
            confirmed = all(p.close_confirmed for p in inflight_hits) and (
                key not in _pending_retirements and key not in _obsolete_inflight
            )
        if not confirmed:
            LOG.warning("强制取消在途启动未被确认，会话保持围栏: %s", script_name)
            return False
        return True
    LOG.info("强制取消 worker 会话: %s", script_name)
    try:
        confirmed = w.force_kill() is not False
    except BaseException:
        if fenceable:
            with _lock:
                w._closing = False
                _remember_retirements([(key, w)])
        raise
    if fenceable:
        with _lock:
            w._closing = False
            if confirmed:
                w._fenced = False
                if _workers.get(key) is w:
                    _workers.pop(key, None)
            else:
                _remember_retirements(
                    [(key, w)]
                )  # 围栏占位同时登记退役：acquire 据此在锁外重试关闭
    if not confirmed:
        # 关停未确认（workerd 的 close_session 超时 / 出错）：脚本可能还在跑。不报「已杀」——
        # 调用方据此走各自的兜底硬杀；句柄仍在池里保持围栏，acquire 重试关闭前不会再分配它（#875 / #837）
        LOG.warning("强制取消未被确认，会话保持围栏: %s", script_name)
        return False
    return True


def force_cancel_input(directory, figures_dir: str) -> bool:
    """Stop only the worker that owns this script-input rendezvous directory."""
    from .scriptinput import DIRNAME

    target, root = _norm_dir(str(directory)), _norm_dir(figures_dir)
    with _lock:
        key = next(
            (
                key
                for key, worker in _workers.items()
                if key[0] == root and _norm_dir(str(worker.out_dir / DIRNAME)) == target
            ),
            None,
        )
        worker = _workers.get(key)
        if worker is not None:
            if getattr(worker, "_closing", False) is True:
                return False  # 另一线程正在关它：没有确认，不报「已杀」
            if not _is_fence_holder(worker):
                del _workers[key]
    if worker is None:
        return False
    if worker.force_kill() is False:
        # 已摘出表：关停未确认的 workerd 句柄改登记退役，同一 key 不得在确认前重开
        with _lock:
            _remember_retirements([(key, worker)])
    return True


def shutdown_all(figures_dir: str | None = None, wait: bool = False) -> None:
    """关闭 worker（进程退出前；给 figures_dir 则只收某个项目的）。
    异步优雅关停 + 兜底 kill。

    `wait=True` 用于**本进程即将退出**的场合：关停跑在 daemon 线程里，
    父进程一走它们就没了，worker 子进程会变成用户机器上的僵尸 python.exe。

    脚本写了死循环时优雅关停根本走不通：`request()` 持着 `w.lock` 等回应
    （现在有超时了，但 build 那一档就是 15 分钟），`shutdown()` 抢同一把锁
    要一直等到它超时，永远走不到 finally 里的 `proc.kill()`。join 超时只是
    不再等，子进程照样活着——所以 `wait=True` 这条「进程即将退出」的路径
    必须硬杀一次兜底。
    （LRU 淘汰路径不动：那里 worker 还可能是正常在跑的慢脚本。）
    """
    close_parked(figures_dir)
    target = _norm_dir(figures_dir) if figures_dir is not None else None
    inflight_hits: list[_PendingSpawn] = []
    with _lock:
        # 正在锁外创建的匹配会话立即移入 `_obsolete_inflight` 并标作废，创建完成即关闭，绝不泄漏进 `_workers`
        inflight_hits = _invalidate_inflight_locked(
            lambda k, _p: target is None or k[0] == target,
            force=wait or target is None,
            allow_waiter_retry=False,
        )
        # Pending watcher closes belong to the project even after detachment.
        # Do not release another reference with a duplicate graceful close.
        pending = [
            (key, worker, None)
            for key, workers in _pending_retirements.items()
            if target is None or key[0] == target
            for worker in workers
        ]
        if target is None:
            # 进程退出路径：不会再 acquire，围栏占位也一并收（wait=True 时还会硬杀兜底）
            victims = list(_workers.items())
            _workers.clear()
            for _key, worker in victims:
                worker.__dict__.pop("render_memo", None)
        else:
            # 项目关闭：同一项目可能重开再 acquire，围栏占位必须留在表里（由 acquire 重试关闭退役）
            victims = _detach_for_retirement([k for k in _workers if k[0] == target])
        _remember_retirements(victims)
    closing = [
        (key, worker, threading.Thread(target=_shutdown_retired, args=(key, worker), daemon=True))
        for key, worker in victims
    ]
    for _, _, thread in closing:
        thread.start()
    if wait:
        for p in inflight_hits:
            p.event.wait(timeout=_SHUTDOWN_JOIN_TIMEOUT)
        if inflight_hits:
            seen = {id(worker) for _, worker, _ in pending} | {
                id(worker) for _, worker, _ in closing
            }
            with _lock:
                extra_pending = [
                    (key, worker, None)
                    for key, workers in _pending_retirements.items()
                    if target is None or key[0] == target
                    for worker in workers
                    if id(worker) not in seen
                ]
            pending = pending + extra_pending
        _finish_shutdown(pending + closing)
    else:
        # A project close/settings change must also eventually reclaim workerd
        # slots. Keep the existing nonblocking Python-worker shutdown behavior.
        workerd_closing = pending + [item for item in closing if isinstance(item[1], WorkerdWorker)]
        if workerd_closing:
            threading.Thread(target=_finish_shutdown, args=(workerd_closing,), daemon=True).start()
    if wait and figures_dir is None:
        # 「本进程即将退出」这条路径顺手把 supervisor 也收掉。不收也不会留孤儿
        # （父进程一走它的 stdin 就 EOF，workerd 自己会退），但那要等到父进程真的
        # 消失；显式关掉能让退出是**可观测**的，冒烟脚本才断言得出来。
        try:
            from . import workerd_client

            workerd_client.reset_client()
        except Exception:  # noqa: BLE001 — 退出路径不许因为收尾动作抛出而中断
            pass


def _finish_shutdown(closing) -> None:
    """Bounded cleanup outside pool/watch locks; unknown sessions stay fenced."""
    for key, worker, thread in closing:
        if thread is not None:
            thread.join(timeout=_SHUTDOWN_JOIN_TIMEOUT)
        if isinstance(worker, WorkerdWorker) or callable(
            getattr(worker, "_terminate_and_reap", None)
        ):
            with _lock:
                unconfirmed = any(old is worker for old in _pending_retirements.get(key, ()))
        else:
            unconfirmed = thread is not None and thread.is_alive()
        if not unconfirmed:
            continue
        LOG.warning("worker 关停未确认，强制 kill: %s", worker.script_name)
        try:
            result = worker.force_kill()
            confirmed = result is True if isinstance(worker, WorkerdWorker) else result is not False
        except Exception:  # noqa: BLE001 — one failed close must not skip the other victims
            confirmed = False
        if confirmed:
            _forget_retirement(key, worker)
        else:
            LOG.warning("worker 强制关停未确认，保留会话退役屏障: %s", worker.script_name)
