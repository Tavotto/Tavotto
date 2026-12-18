"""**一个** Python 环境同时被谁占着——safe worker / native 会话 / pip 安装
共用的唯一一张表（ADR 0021 §6）。

## 为什么必须只有一张表

`#177`（ADR 0019）给依赖安装做了独占：装包期间先 `shutdown_workers_using()`
收掉池里的 worker，再让 `pool.get()` 拒起新的。那把锁装在 `pool` 里，键是
解释器路径——**而 native 会话不经过池**（它由 `tavotto run` CLI 自己
`Popen` 用户的解释器）。也就是说：

> 用户握着 live Figure 的同时，另一个请求可以往**同一个解释器**装包。
> pip 会替换 / 删除已有包的文件，而那个进程还在跑。

这不是"漏了一个分支"，是**实现方式决定的机制盲区**：那把锁只看得见它自己
管着的那些进程。所以解药不是在 pool 里再加一张 `_native_busy`——那样就有了
两张表，而"两张表"这个形状本身就保证了它们迟早会不一致。

`pool._mutating` 整个搬到这里，`pool` 变成消费者；native 会话在这里登记
租约。三方问的是同一张表。

## 状态

```text
idle              没人用
safe_workers      池里有 worker 用着这个解释器（由 pool 报告，不在这里记）
native_sessions   有 tavotto run 会话在用（在这里记）
mutating          正在装包（在这里记）
```

另有一种**保留型**租约（`acquire_retain`，AI 修复的 `change_python` 用）：只让受管环境的旧代不被 `retire_unused`
清掉，**不是状态**——不挡 `mutating()`、不挡 native 会话（native 租约才挡换代 / 装包）。

`safe_workers` 不在本模块存表：那是 `pool._workers` 的事实，重复存一份就是
第二个权威。本模块只回答"能不能开始改这个环境"和"能不能在这个环境上起
native 会话"，前者由 pool 在进入 mutating 时自己收掉 worker。

## 两条方向相反的拒绝

| 谁先来 | 谁被拒 | 码 |
|---|---|---|
| 正在装包 | 起 native 会话 / 起 safe worker | `environment_mutating` |
| 有活跃 native 会话 | 装包 | `environment_in_use_by_native_session` |
| 正在采用（`inspecting`：体检 + 提交决定） | 装包 | `environment_mutating`（采用不挡 native 会话与 worker） |
| 正在装包 | 采用 | `environment_mutating` |

**有 native 会话时不自动杀它**：那个进程是用户的，里面可能有跑了两小时的
计算。装依赖是一件可以等的事，杀掉用户的脚本不是。

纯标准库。
"""

from __future__ import annotations

import contextlib
import os
import threading

from . import runcodes

STATE_IDLE = "idle"
STATE_SAFE_WORKERS = "safe_workers"
STATE_NATIVE_SESSIONS = "native_sessions"
STATE_MUTATING = "mutating"

#: 环境正在被改动时新起会话的 code（可恢复，不是故障）。
#: **与 `pool.ENVIRONMENT_MUTATING` 是同一个值**——pool re-export 它。
ENVIRONMENT_MUTATING = "environment_mutating"
ENVIRONMENT_IN_USE_BY_NATIVE = runcodes.ENVIRONMENT_IN_USE_BY_NATIVE_SESSION

_lock = threading.Lock()
#: 与 `_lock` 同一把锁：独占改动（`mutating()`）结束时叫醒等它的人（`wait_while_mutating`）
_released = threading.Condition(_lock)
#: env_key -> 这次改动的 owner key（受管环境先拿锁、后建解释器，所以一次
#: 改动可能登记两个 env_key，靠 owner 归属清理）。
_mutating: dict[str, str] = {}
#: env_key -> {session_id}
_native: dict[str, set[str]] = {}
#: env_key -> 正在对它做「采用前体检 + 提交决定」的人数（`inspecting()`）。体检量的是这个环境此刻的样子，
#: 装包在这个窗口里改它，体检结论就是半截的——所以安装（`mutating`）要等这些人走完。
_inspecting: dict[str, int] = {}
#: env_key -> {owner}。**保留型**占用（AI 修复的 `change_python` 用）：只表示「这一代先别被 `retire_unused` 清掉」，
#: 不是 native 会话——`mutating()` 不因它拒绝（换代事务照常拿独占锁），`deprepair._generation_in_use` 认它。
_retained: dict[str, set[str]] = {}


class EnvironmentBusy(RuntimeError):
    """这个环境上已经有一个改动在跑（同一环境不允许并发 pip）。

    `code` 让调用方分诊两种完全不同的忙：另一次安装（`environment_mutating`）
    还是有人在跑脚本（`environment_in_use_by_native_session`）。前者等几十秒
    就好，后者要用户自己去结束那个脚本。
    """

    def __init__(self, message: str, code: str = ENVIRONMENT_MUTATING, **extra):
        super().__init__(message)
        self.code = code
        self.extra = extra


def env_key_of(python: str) -> str:
    """解释器路径 → 环境 key（与 `deprepair._env_key` 同一份归一）。"""
    return os.path.normcase(os.path.normpath(os.path.abspath(str(python))))


# --------------------------------------------------------------------------
# 查询
# --------------------------------------------------------------------------
def is_mutating(python: str) -> bool:
    with _lock:
        return bool(python) and env_key_of(python) in _mutating


def wait_while_mutating(python: str, timeout: float) -> bool:
    """等这个解释器上的独占改动结束（至多 `timeout` 秒）；回 True = 此刻没有改动在占着它。

    给「会话被池收走、请求一个字节没发」的重取用（撤销受管安装，ADR 0239 D4-3）：收它的那个事务此刻可能还握着
    租约，马上重取只会撞上 `environment_mutating`；等它交接完再取，就落在撤销后的环境上。"""
    if not python:
        return True
    k = env_key_of(python)
    with _released:
        return _released.wait_for(lambda: k not in _mutating, timeout)


def is_mutating_key(key: str) -> bool:
    """按**合成 key** 查（受管环境还没建出来时它没有解释器路径，
    `deprepair._env_key` 给的是 `tavotto_managed:<项目指纹>`）。"""
    with _lock:
        return bool(key) and key in _mutating


def native_sessions_on(python: str) -> list[str]:
    with _lock:
        return sorted(_native.get(env_key_of(python), ()))


def state_of(python: str, *, safe_workers: int = 0) -> str:
    """这个环境现在是什么状态。`safe_workers` 由调用方（pool）报，不在这里存。"""
    key = env_key_of(python)
    with _lock:
        if key in _mutating:
            return STATE_MUTATING
        if _native.get(key):
            return STATE_NATIVE_SESSIONS
    return STATE_SAFE_WORKERS if safe_workers else STATE_IDLE


def snapshot() -> dict:
    """诊断用：每个环境上现在有什么。**只回数量与 session id，不回路径内容。**"""
    with _lock:
        return {
            "mutating": sorted(_mutating),
            "native": {k: sorted(v) for k, v in _native.items() if v},
            "retained": {k: sorted(v) for k, v in _retained.items() if v},
        }


# --------------------------------------------------------------------------
# native 租约
# --------------------------------------------------------------------------
def acquire_native(python: str, session_id: str) -> None:
    """给一条 native 会话登记租约。环境正在装包时**拒绝**。

    在**起用户 Python 之前**调用：半装完的 site-packages 上 import 到一半是
    最难解释的一档失败（有时成功、有时缺一个子模块），而 native 里那次失败
    发生在**用户自己的脚本**上，他会去怀疑自己的代码。
    """
    key = env_key_of(python)
    with _lock:
        if key in _mutating:
            raise EnvironmentBusy(
                "这个 Python 环境正在安装依赖，请稍候再试。", code=ENVIRONMENT_MUTATING
            )
        _native.setdefault(key, set()).add(session_id)


def release_native(python: str, session_id: str) -> None:
    """会话结束（正常 / 崩溃 / CLI 挂了）——**必须在 finally 里调**。

    漏掉一次的后果不是"这条会话还占着"，是**这个环境从此再也装不了依赖**，
    而用户完全看不出为什么（他明明已经关掉了那个终端）。
    """
    key = env_key_of(python)
    with _lock:
        alive = _native.get(key)
        if not alive:
            return
        alive.discard(session_id)
        if not alive:
            _native.pop(key, None)


def acquire_retain(python: str, owner: str) -> None:
    """保留型租约：让这个解释器所在的受管环境那一代不被 `managedenv.retire_unused` 清理，直到 `release_retain`。
    与 native 租约的区别：**不挡** `mutating()`（换代 / 装包照常），也不挡 native 会话；不会失败。"""
    with _lock:
        _retained.setdefault(env_key_of(python), set()).add(owner)


def release_retain(python: str, owner: str) -> None:
    key = env_key_of(python)
    with _lock:
        alive = _retained.get(key)
        if not alive:
            return
        alive.discard(owner)
        if not alive:
            _retained.pop(key, None)


def retained_on(python: str) -> list[str]:
    with _lock:
        return sorted(_retained.get(env_key_of(python), ()))


@contextlib.contextmanager
def native_lease(python: str, session_id: str):
    """`acquire_native` + 保证释放。拿不到时**不进入 `try`**——那样 finally
    会去释放一条从没登记过的租约，把别人的那条也一起清掉。"""
    acquire_native(python, session_id)
    try:
        yield
    finally:
        release_native(python, session_id)


# --------------------------------------------------------------------------
# 改动（pip 安装）独占
# --------------------------------------------------------------------------
@contextlib.contextmanager
def mutating(key: str, python: str = ""):
    """装依赖期间独占一个环境。**行为与 `#177` 的 `pool.mutating_environment`
    逐条相同**，只多了一条：有活跃 native 会话时拒绝。

    `key` 由调用方给（受管环境还没建出来时它还没有解释器路径）。解释器路径
    已知时**两个 key 都登记**，否则"建完 venv 再装包"那段窗口里，另一个请求
    可以按解释器路径拿到锁。
    """
    keys = {k for k in (key, env_key_of(python) if python else "") if k}
    with _lock:
        busy = [k for k in keys if k in _mutating]
        if busy:
            raise EnvironmentBusy(
                f"这个环境上已经有一个安装在进行中: {busy[0]}", code=ENVIRONMENT_MUTATING
            )
        checking = [k for k in keys if _inspecting.get(k)]
        if checking:
            raise EnvironmentBusy(
                "这个环境正在被检查或采用，请稍候再试。", code=ENVIRONMENT_MUTATING
            )
        held = [k for k in keys if _native.get(k)]
        if held:
            raise EnvironmentBusy(
                runcodes.message_for(ENVIRONMENT_IN_USE_BY_NATIVE),
                code=ENVIRONMENT_IN_USE_BY_NATIVE,
                native_sessions=sorted(_native[held[0]]),
            )
        for k in keys:
            _mutating[k] = key
    try:
        yield
    finally:
        with _lock:
            # **按归属清，不是按进入时那几个 key 清**：受管环境是先拿锁、
            # 后建出解释器的，那条路径上 `note_mutating_python()` 会再登记
            # 一个 key。只清进入时那几个的话，解释器那条会永远留在表里，
            # 之后对这个环境的任何操作都被判成"正在安装"。
            for k in [k for k, owner in _mutating.items() if owner == key]:
                _mutating.pop(k, None)
            _released.notify_all()


@contextlib.contextmanager
def inspecting(python: str):
    """采用一个候选环境期间（体检 → 提交决定）占住它：与 `mutating()` 互斥，两种先后各自只有一个结局。

    以前采用只在体检**之后**问一次 `is_mutating`：另一个项目已经在往这个解释器里装包时，体检量到的是装到一半的
    环境；装包在这一问之后才开始，则这里一点也看不见——项目于是按过期的体检结论被钉上，或决定已经落盘、随后
    开图才失败（Codex 评 #915 补审 P2）。现在：装包在跑 -> 这里抛 `EnvironmentBusy(environment_mutating)`，
    不体检；先拿到这里 -> 装包被 `mutating()` 拒、让用户等采用结束。**不**挡 native 会话与 safe worker
    （采用不改环境，只读它），也不挡别的采用（计数）。"""
    key = env_key_of(python)
    with _lock:
        if key in _mutating:
            raise EnvironmentBusy(
                "这个环境正在安装依赖，请等它结束再采用。", code=ENVIRONMENT_MUTATING
            )
        _inspecting[key] = _inspecting.get(key, 0) + 1
    try:
        yield
    finally:
        with _lock:
            left = _inspecting.get(key, 0) - 1
            if left > 0:
                _inspecting[key] = left
            else:
                _inspecting.pop(key, None)


def unless_mutating(action):
    """没有任何环境在改动时，在**同一把锁里**执行 `action` 并回它的返回值；
    有改动在跑就抛 `EnvironmentBusy(environment_mutating)`。

    给全局渲染解释器的改动用（Codex 评审 #469 P1）：依赖安装在租约里复查
    「全局解释器有没有被钉上」，而 `PATCH /api/engine/environment` 与安装之间
    本来没有任何锁——`_refuse_if_pinned()` 通过之后再钉，pip 照样不可逆地写进
    一个渲染不会再用的环境。改动经这里走，两种先后各自只有一个结局：先钉上 →
    租约里的复查看见它；先拿到租约 → 改动被拒、让用户等安装结束。`action`
    在锁里跑，只能是不回头碰 envlease 的短操作（写一次 config）。
    """
    with _lock:
        if _mutating:
            raise EnvironmentBusy(
                f"有安装正在进行中，暂时不能改渲染解释器: {sorted(_mutating)[0]}",
                code=ENVIRONMENT_MUTATING,
            )
        return action()


def note_mutating_python(key: str, python: str) -> None:
    """受管环境**建出来之后**把解释器路径也登记进同一次改动。"""
    if not python:
        return
    with _lock:
        if key in _mutating:
            _mutating[env_key_of(python)] = key


def reset_for_tests() -> None:
    """只给用例用：把两张表清空。"""
    with _lock:
        _mutating.clear()
        _native.clear()
        _retained.clear()
        _inspecting.clear()
        _released.notify_all()
