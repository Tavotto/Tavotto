"""改用户脚本：按脚本的锁与唯一的写入口（ADR 0110 §五）。

本机服务并发处理请求，「判一次再写」的每一段都得在同一把锁里做完，否则判过的结论在写的那一刻已经
不成立（Codex 评 #730 两条 P1：Agent 起在改写的快照之后；回滚的「是不是 AI 那一版」判在改写落地之前）。
锁按脚本的真实路径（realpath + normcase）分，同一线程可重入。

`script_guard` 的持有者——**全部**调用方（`tests/test_script_lock.py` 从源码里枚举出来与这张表对账；
新增写脚本的入口先加到这里）：

* `ai_bridge._run`（`run` 的外壳先开内置 AI 任务再调它）：从「脚本在不在」到快照、起 Agent 进程、登记进 `SESSIONS`。之后由 Agent 进程自己写，
  它 `running` 期间改写 / 复原在锁里判 `script_busy` 让路。
* `ai_bridge.revert`：「是不是 AI 改完的那一版」的判定到写回快照。
* `ai_bridge.resume_figure_edit`：复核候选与项目基线、预留跨进程任务并登记续跑；锁序与 `run` 一致。
* `scriptbackup.replace`：校验和 → 两处备份 → 替换（改写与复原共用）。
* `scriptstyle.commit`：核对 R 源码、排版和工作副本，备份并提交写回。
* `scriptstyle.recover`：按源码和排版的当前哈希恢复未完成的写回。
* `app.api_native_ggplot2_start`：检查 R 源码恢复日志后启动对应脚本。
* `app.api_script_edit_commit`：锁内复判 `script_busy` → 重算 → `scriptbackup.replace`。
* `app.api_script_backups_restore`：锁内复判 `script_busy` → 算复原字节 → `scriptbackup.replace`。
* `ai_figure_edit.commit`（TAF 改图，ADR 0138 Phase 3）：锁内核项目里的脚本仍是起跑时那一版 → `write_script` 写回
  候选；会话此刻仍是 `running`，别的改写 / 复原照旧按 `script_busy` 让路。
* `ai_data_task.commit`（TAF 数据出图，ADR 0138 Phase 5b / ADR 0178 v2）：项目锁内核 stem 未被占用 → `create_script` **新建**模板脚本
  （已存在就失败，永不覆盖）→ 登记。v2 的 `TemplateExecutorV2.commit` 同名同规矩：另持**公共模块**的锁、`create_script` 新建
  （字节相同则复用、不同则什么都不写），锁序固定为公共模块在外、脚本在内。
* `ai_convert.adopt`（同上）：持**原脚本**的锁，锁内调 `_adopt_locked`——先核原脚本字节仍是起跑基线，再 `create_script`
  **新建**兄弟脚本；锁序固定：原脚本在外、目标兄弟脚本在内，两步之间别处的编辑被锁挡住。
* `ai_convert._adopt_locked`（`adopt` 的锁内部分）：逐个候选名持**目标兄弟脚本**的锁 `create_script`
  （`<名>.py` / `<名>_2.py` …，已存在换下一个号，永不覆盖）。
* `ai_data_prepare.adopt`（数据准备，ADR 0215）：用户采用后，项目锁（`inputremap.project_mutex`）内逐个持**目标文件**的锁（准备脚本、整理好的表），
  都只经 `create_script` **新建**（已存在即失败，永不覆盖；任一件失败就回滚本次已建的）。表不是脚本，但与脚本同一个「只新建、持锁」的写入口。
* `ai_data_prepare._place_runtime`（`adopt` 的一部分，ADR 0249 第 2 期）：脚本 import 了读表模块时，持**目标模块**的锁，核「不存在 / 字节相同 / 被改过」
  后只经 `create_script` **新建**（相同复用、不同则采用失败，永不覆盖）。它嵌在 `adopt` 的脚本 / 表锁之内，与 v2 提交「公共模块在外」顺序相反；
  两条路都整段在 `inputremap.project_mutex` 里，不会互相死等。
* `snapshots.restore_script`（AI 修复工具箱，ADR 0149 §七）：AI 修复的动作事后核对发现原脚本被改了，持这份脚本的锁、`write_script` 把**执行前读到的原字节**写回；从不写新内容。
* `scriptbackup.backup_only`（修改方案，ADR 0206 二期）：只做两处备份、不替换原件（生成期间脚本被改过时，把「此刻」与「起跑快照」都存下，由用户决定）。
* `app.api_change_plans_apply_script`（同上）：锁内核脚本仍是生成方案时那一版 → `scriptbackup.replace` 写入候选字节。
* `app.api_change_plans_undo_script`（同上）：锁内核脚本仍是应用之后那一版 → `scriptbackup.replace` 按备份还原。
* `app.api_change_plans_restore_script`（同上）：用户点「恢复到开始前的版本」→ 锁内核此刻摘要 → `scriptbackup.replace` 写回起跑快照。

`script_guards`（复数）一次持有**多份**脚本的锁，只给 AI 修复工具箱 `run_command` 第②档（沙盒外执行）用：不论调用方怎么列，按规范化真实路径排序、
逐把**非阻塞**抢，抢不齐就全放掉退避重来，超时抛 `TimeoutError`——绝不阻塞等待一把锁，所以不会与「持 A 等 B」的入口互等死锁。它不写任何字节；恢复仍经 `write_script`。

写脚本字节只经 `write_script()` / `create_script()`：没持有这份脚本的锁就抛——门禁落在写的那一刻，不靠调用方记得。
纯标准库 + `atomicio`；Flask 父进程 import。
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
from pathlib import Path

from . import atomicio

_LOCKS: dict[str, threading.RLock] = {}
_OWNERS: dict[str, list[int]] = {}  # key -> 持有线程的 ident（可重入：同一线程可叠几层）
_GUARD = threading.Lock()


def script_key(script_path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.realpath(script_path))


@contextlib.contextmanager
def script_guard(script_path: str | os.PathLike):
    """持有这份脚本的锁（同一真实路径同一把，同一线程可重入）。持有者见模块说明。"""
    key = script_key(script_path)
    with _GUARD:
        lock = _LOCKS.setdefault(key, threading.RLock())
    with lock:
        _OWNERS.setdefault(key, []).append(threading.get_ident())
        try:
            yield
        finally:
            _OWNERS[key].pop()


@contextlib.contextmanager
def script_guards(script_paths, *, timeout: float = 30.0):
    """一次持有多份脚本的锁（见模块说明）：非阻塞抢全、抢不齐全放掉再试，超时 `TimeoutError`。同一线程可重入。"""
    keys = sorted({script_key(p) for p in script_paths})
    deadline = time.monotonic() + timeout
    while True:
        got: list[tuple[str, threading.RLock]] = []
        with _GUARD:
            locks = [(k, _LOCKS.setdefault(k, threading.RLock())) for k in keys]
        for key, lock in locks:
            if not lock.acquire(blocking=False):
                break
            got.append((key, lock))
        if len(got) == len(locks):
            break
        for _key, lock in reversed(got):
            lock.release()
        if time.monotonic() >= deadline:
            raise TimeoutError("scripts are busy")
        time.sleep(0.05)
    for key, _lock in got:
        _OWNERS.setdefault(key, []).append(threading.get_ident())
    try:
        yield
    finally:
        for key, lock in reversed(got):
            _OWNERS[key].pop()
            lock.release()


def held(script_path: str | os.PathLike) -> bool:
    """当前线程是不是持有这份脚本的锁。"""
    return threading.get_ident() in _OWNERS.get(script_key(script_path), ())


def write_script(script_path: str | os.PathLike, data: bytes, *, mode: int | None = None) -> None:
    """原子地写用户脚本（`atomicio.write_bytes`）；**必须**在这份脚本的 `script_guard` 里调。"""
    if not held(script_path):
        raise RuntimeError(f"写用户脚本必须持有它的 script_guard：{Path(script_path).name}")
    atomicio.write_bytes(Path(script_path), data, mode=mode)


def create_script(script_path: str | os.PathLike, data: bytes) -> None:
    """**新建**一份用户脚本：目标已存在（文件、目录、链接）就抛 `FileExistsError`，永不覆盖；**必须**在它的 `script_guard` 里调。

    `O_CREAT | O_EXCL` 由文件系统原子判定「不存在才建」（并发的两个新建只有一个成功，链接不会被跟随）。写到一半失败就删掉
    这份**刚由自己建出来的**文件，不留半截。"""
    if not held(script_path):
        raise RuntimeError(f"写用户脚本必须持有它的 script_guard：{Path(script_path).name}")
    path = Path(script_path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o644)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        atomicio.fsync_dir(path.parent)  # 名字本身落盘；失败同样整体放弃
    except BaseException:
        with contextlib.suppress(OSError):
            path.unlink()
        raise
