"""一个 Python 环境的**跨进程**改动锁（Agent 工具对齐 ADR 第 2 期）。

`envlease` 是进程内的表：桌面的修复会话与宿主（MCP 进程）里的修复会话各有一张，彼此看不见，两边可以同时往同一个环境里 pip。
这里补一把按环境路径的文件锁（POSIX `flock` / Windows `msvcrt.locking`，非阻塞），进程退出或崩溃由系统释放，不会留下死锁。
`pool.mutating_environment` 进入时取、退出时放——所有往环境里写包的路径（修复工具、依赖准备）因此共用这一把。

拿不到锁 = 另一个进程正在改这个环境。两种处置（维护者 Desk 卡 c-9a8370a467 `lock=wait`）：

* **桌面（缺省）排队等**：每 `WAIT_INTERVAL` 秒再试一次，经 `notify` 告诉界面「正在等待另一处安装完成…」，等满 `WAIT_TIMEOUT` 抛带 `timed_out` 的
  `EnvironmentBusy`（一句话 + 下一步：重试 / 取消），取消（`cancel` 事件）抛 `code="cancelled"`；等待期间每次轮询都经 `notify` 报活，不会被看门狗当成卡死；
* **宿主（MCP 进程）不等**：直接抛 `EnvironmentBusy(environment_mutating)`，由 `fixhost` 回 `next: ask_user`（宿主的调用不能挂十分钟）。
锁文件建不出来（只读盘、权限）时**放行**：这把锁是额外的保护，不能反过来让修复整体不可用。纯标准库。
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import os
import threading
import time
from pathlib import Path

from . import envlease

#: 锁文件所在子目录（数据目录下）
LOCK_DIR = "env-locks"
#: 排队等的轮询间隔与总时限（秒）
WAIT_INTERVAL = 2.0
WAIT_TIMEOUT = 600.0
#: 缺省是否排队等：桌面 True；宿主（MCP 进程）在起修复会话时改成 False（`fixhost.start`）
DEFAULT_WAIT = True
#: 给 `notify` 的状态码（界面按它显示 i18n 文案 `activity.waiting` / `activity.waitTimeout`，引擎不写用户可见的句子）：
#: 正在排队等 / 等满时限 / 不再等（空串）
NOTIFY_WAITING = "waiting"
NOTIFY_TIMEOUT = "timeout"
#: 等满时限的异常消息：给模型看的英文（用户看到的是界面那句）
TIMEOUT_MESSAGE = (
    "The installation in this environment by another Tavotto window or session is still not finished after "
    "waiting. Nothing was changed. Try again later, or cancel this operation."
)
CANCELLED_CODE = "cancelled"

_policy: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "tavotto_envlock_policy", default=None
)


@contextlib.contextmanager
def wait_policy(*, wait: bool | None = None, cancel: threading.Event | None = None, notify=None):
    """这一段代码里（同线程 / 同上下文）取环境锁时的处置：是否排队等、可取消的事件、给界面报进度的回调 `notify(状态码)`（`NOTIFY_*`；空串 = 不再等）。"""
    outer = (
        _policy.get() or {}
    )  # 没说的项沿用外层的（宿主的 `wait=False` 不能被里层执行器的 `cancel` / `notify` 设置冲掉）
    token = _policy.set(
        {
            "wait": outer.get("wait") if wait is None else wait,
            "cancel": outer.get("cancel") if cancel is None else cancel,
            "notify": outer.get("notify") if notify is None else notify,
        }
    )
    try:
        yield
    finally:
        _policy.reset(token)


def _path_for(identity: str) -> Path:
    from . import config

    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return config.data_dir() / LOCK_DIR / f"{digest}.lock"


def _try_lock(fd: int) -> bool:
    """非阻塞独占；True = 拿到，False = 别人握着。其它错误向上抛（由调用方放行）。"""
    if os.name == "nt":
        import msvcrt

        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _unlock(fd: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


def _busy(message: str, **extra):
    return envlease.EnvironmentBusy(message, code=envlease.ENVIRONMENT_MUTATING, **extra)


def _wait_for(fd: int) -> None:
    """别的进程握着锁：按策略排队等到拿到（返回）；不等 / 超时 / 取消时抛 `EnvironmentBusy`。"""
    pol = _policy.get() or {}
    wait = DEFAULT_WAIT if pol.get("wait") is None else bool(pol["wait"])
    if not wait:
        raise _busy("另一个 Tavotto 进程正在改这个环境，请等它结束再试。")
    cancel = pol.get("cancel")
    notify = pol.get("notify")

    def say(text: str) -> None:
        if callable(notify):
            try:
                notify(text)
            except Exception:  # noqa: BLE001 - 报进度失败不影响等待
                pass

    deadline = time.monotonic() + WAIT_TIMEOUT
    timed_out = False
    try:
        while True:
            say(NOTIFY_WAITING)
            if cancel is not None:
                if cancel.wait(WAIT_INTERVAL):
                    raise envlease.EnvironmentBusy(
                        "已取消，没有改动这个环境。", code=CANCELLED_CODE
                    )
            else:
                time.sleep(WAIT_INTERVAL)
            if _try_lock(fd):
                return
            if time.monotonic() >= deadline:
                timed_out = True
                raise _busy(TIMEOUT_MESSAGE, timed_out=True)
    finally:
        say(NOTIFY_TIMEOUT if timed_out else "")


@contextlib.contextmanager
def hold(key: str, python: str = ""):
    """独占一个环境的跨进程锁。`python` 已知时按解释器路径（与 `envlease.env_key_of` 同一份归一）识别，否则按调用方的 `key`。"""
    identity = envlease.env_key_of(python) if python else str(key)
    fd = -1
    try:
        path = _path_for(identity)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
        if os.name == "nt" and os.fstat(fd).st_size == 0:
            os.write(fd, b"\0")  # msvcrt.locking 锁的是文件里的一个字节
        os.lseek(fd, 0, os.SEEK_SET)
        got = _try_lock(fd)
    except OSError:
        if fd >= 0:
            os.close(fd)
        yield  # 锁文件不可用：放行（见模块说明）
        return
    if not got:
        try:
            _wait_for(fd)
        except BaseException:
            os.close(fd)
            raise
    try:
        yield
    finally:
        _unlock(fd)
        os.close(fd)
