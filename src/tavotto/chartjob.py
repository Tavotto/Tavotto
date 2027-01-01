"""图表文档的后台核对、画图进程与画图复用：不认识任何来源。

同一份文档只有最后一次提交算数：更早的立即作废，正在跑的在下一个步骤边界停下
（``checkpoint``），画图进程不强杀；正在跑用户脚本的那一组直接结束（``run_owned``）。状态只在本进程里，重开进程后是 ``unknown``。
"""

from __future__ import annotations

import contextlib
import itertools
import logging
import os
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

_log = logging.getLogger(__name__)

DEADLINE_S = 180.0  # 从提交起算；过了还没有结论就按超时报
_KEPT_JOBS = 64
IDLE_S = 300.0  # 这么久没人画图，画图进程就关掉；下次再起
_KEPT_DRAWINGS = 32

_local = threading.local()
_lock = threading.Lock()
_queue: queue.SimpleQueue = queue.SimpleQueue()
_worker: threading.Thread | None = None
_count = itertools.count(1)
_jobs: dict[int, dict] = {}
_latest: dict[str, int] = {}


class Superseded(BaseException):
    """后面又有新的编辑：这次核对不用做完。不是 Exception，免得被当成普通失败接住。"""


def checkpoint() -> None:
    """起子进程之前调用。"""
    job = getattr(_local, "job", None)
    if job is not None and job["stop"].is_set():
        raise Superseded


def _status(seq: int, state: str, code: str = "", **more) -> dict:
    result = {
        "seq": seq,
        "state": state,
        "code": code,
        "params": more.get("params", {}),
        "reason": more.get("reason", ""),
        "records": more.get("records", []),
    }
    if local := more.get("local_only"):
        result["local_only"] = local
    return result


def _settle(job: dict, result: dict) -> None:
    """第一个结论算数：作废和超时之后，迟到的结果不再覆盖。调用方持锁。"""
    if job["result"] is None:
        job["result"] = result
        job["done"].set()


def _run(job: dict, check) -> None:
    seq = job["seq"]
    if job["stop"].is_set():
        return
    _local.job = job
    try:
        result = _status(seq, **check())
    except Superseded:
        result = _status(seq, "superseded")
    except BaseException:  # noqa: BLE001 —— 线程里的任何失败都要落成状态
        _log.exception("chart copy check failed")
        result = _status(seq, "failed", "chart_copy_check_failed")
    finally:
        _local.job = None
    with _lock:
        _settle(job, result)


def _serve() -> None:
    while True:
        _run(*_queue.get())


def _queued(job: dict, check) -> None:
    """一次只跑一个。线程是 daemon：进程要退出时不等没核完的那一份。调用方持锁。"""
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_serve, name="chart-copy", daemon=True)
        _worker.start()
    _queue.put((job, check))


def _stale(key: str) -> None:
    """这份文档换了内容：它先前那次核对作废。调用方持锁。"""
    if old := _jobs.get(_latest.pop(key, None)):
        old["stop"].set()
        old["result"] = _status(old["seq"], "superseded")  # 已出的结论也过期了
        old["done"].set()


def forget(document: str) -> None:
    with _lock:
        _stale(document)


def submit(document: str, check=None, *, came_from: str = "") -> dict:
    """排一次核对；``check()`` 回 ``{state, code, …}``。``check=None`` 表示无可核、直接可以。

    ``document`` 是改后的文档，``came_from`` 是改之前读的那一份：两处先前的核对作废，
    别的文档（哪怕来自同一个原脚本）互不影响。
    """
    with _lock:
        seq = next(_count)
        _stale(document)
        if came_from:
            _stale(came_from)
        job = dict(seq=seq, stop=threading.Event(), done=threading.Event(), result=None)
        job["since"] = time.monotonic()
        _jobs[seq], _latest[document] = job, seq
        for stale in list(_jobs)[:-_KEPT_JOBS]:
            del _jobs[stale]
        if check is None:
            _settle(job, _status(seq, "ok"))
        else:
            _queued(job, check)
        return dict(job["result"] or _status(seq, "pending"))


def status(seq: int, wait: float = 0.0) -> dict:
    job = _jobs.get(seq)
    if job is None:
        return _status(seq, "unknown")
    left = job["since"] + DEADLINE_S - time.monotonic()
    if wait > 0:
        job["done"].wait(max(min(wait, left), 0))
    with _lock:
        if job["result"] is None and time.monotonic() >= job["since"] + DEADLINE_S:
            job["stop"].set()
            _settle(job, _status(seq, "failed", "chart_copy_check_timeout"))
        return dict(job["result"] or _status(seq, "pending"))


# ---- 画图进程 ------------------------------------------------------------
# 本进程所有画图用同一个空项目目录，于是只起一个画图进程（它只收有界的数据模型，不跑脚本）。
# 进程退出或崩溃时它的协议管道到头，自己结束；意外退出后引擎池下一次取用时重起。

_use = threading.Lock()
_folder: tempfile.TemporaryDirectory | None = None
_drawing = 0
_idle_timer: threading.Timer | None = None


def _close_if_idle() -> None:
    from .engine import pool

    with _use:  # 持锁到摘出池子为止：此刻不会有人拿到正要关的那个
        if _drawing or _folder is None:
            return
        pool.shutdown_all(figures_dir=_folder.name)


@contextlib.contextmanager
def project():
    """画图子进程要一个项目目录来挑解释器；文档本身不带项目，借本进程固定的一个空目录。"""
    global _folder, _drawing, _idle_timer
    with _use:
        _folder = _folder or tempfile.TemporaryDirectory()
        _drawing += 1
        if _idle_timer is not None:
            _idle_timer.cancel()
            _idle_timer = None
    try:
        yield Path(_folder.name)
    finally:
        with _use:
            _drawing -= 1
            if not _drawing:
                _idle_timer = threading.Timer(IDLE_S, _close_if_idle)
                _idle_timer.daemon = True
                _idle_timer.start()


# ---- 跟着应用走的外部进程 -------------------------------------------------
# 跑用户脚本的子进程连同它再起的进程单独成组（Windows 上是一个 Job）：超时、核对作废时整组
# 结束；应用退出或崩溃时也一起结束，脚本死循环不会留在机器上。自己另开会话的后代管不到。

# 应用手里的管道一断（怎么退出的都一样）就结束那一组；收到一行说明已经跑完，什么都不做
_GUARD = 'read -r _ && exit 0; kill -9 "-$1"'
_POLL_S = 0.2  # 多久看一次这次核对是否已经作废


def run_owned(argv: list[str], *, timeout: float, env: dict) -> subprocess.CompletedProcess:
    """``subprocess.run(capture_output=True)``，按 UTF-8 读输出，外加整组的生命周期。"""
    windows = os.name == "nt"
    process = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",  # R 在中文 Windows 上可能按系统编码写报错
        env=env,
        start_new_session=not windows,
    )
    guard = job = None
    try:
        if windows:
            from .engine import desktopproc

            job = desktopproc._windows_job_for(process)  # noqa: SLF001 —— KILL_ON_JOB_CLOSE
        else:
            guard = subprocess.Popen(
                ["/bin/sh", "-c", _GUARD, "sh", str(process.pid)],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,  # 终端的 Ctrl-C 不能先把它带走
            )
        deadline = time.monotonic() + timeout
        while True:
            checkpoint()  # 这次核对作废了就不等脚本跑完
            left = deadline - time.monotonic()
            try:
                out, err = process.communicate(timeout=max(min(left, _POLL_S), 0))
                break
            except subprocess.TimeoutExpired:
                if left <= _POLL_S:
                    raise subprocess.TimeoutExpired(argv, timeout) from None
    finally:
        _end_group(process, job)
        # 收尸并关掉管道；脱离了这一组的后代可能还攥着管道，不无限等它
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.communicate(timeout=5)
        process.wait()
        if guard is not None:
            with contextlib.suppress(OSError):
                guard.stdin.write(b"done\n")
                guard.stdin.close()
            guard.wait()
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


def _end_group(process: subprocess.Popen, job) -> None:
    """结束还活着的成员：超时的脚本，或者脚本留在后台的进程。只动自己起的这一组。"""
    if job is not None:
        job.kill()
        job.close()
    elif os.name != "nt":
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
    process.kill()  # Windows 上没建成 Job 时，至少结束直接子进程


# ---- 画图复用 ------------------------------------------------------------


class _Drawings(dict):
    def __setitem__(self, key, value):
        with _lock:
            super().__setitem__(key, value)
            while len(self) > _KEPT_DRAWINGS:
                del self[next(iter(self))]


drawings = _Drawings()
_fonts: tuple | None = None


def _font_folders() -> tuple:
    home = Path.home()
    roots = [Path(__file__).parent / "resources" / "fonts"]
    if sys.platform == "darwin":
        roots += [Path("/System/Library/Fonts"), Path("/Library/Fonts"), home / "Library/Fonts"]
    elif os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        roots += [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"]
        roots += [local / "Microsoft/Windows/Fonts"]
    else:
        roots += [Path("/usr/share/fonts"), home / ".fonts", home / ".local/share/fonts"]
    return tuple(
        (folder, os.stat(folder).st_mtime_ns) for root in roots for folder, _, _ in os.walk(root)
    )


@contextlib.contextmanager
def reusing():
    """这一段里的画图可以沿用同一进程里画过的、输入逐字节相同的那一张。"""
    global _fonts
    if (now := _font_folders()) != _fonts:
        drawings.clear()  # 装了或删了字体：同样的输入可能画得不一样
        _fonts = now
    before = getattr(_local, "reusing", False)
    _local.reusing = True
    try:
        yield
    finally:
        _local.reusing = before


def is_reusing() -> bool:
    return getattr(_local, "reusing", False)
