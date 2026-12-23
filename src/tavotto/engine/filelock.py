"""跨进程文件锁原语（POSIX `fcntl.flock` / Windows `msvcrt.locking`，纯标准库）。

叶子模块，不导入引擎里的任何东西：`config` 与 `layoutsession`（后者依赖前者）要用同一份实现而不成 import 环。
其他调用方照旧经 `layoutsession.acquire_file_lock` / `release_file_lock` 用它。
"""

from __future__ import annotations

import errno
import logging
import os
import time
from pathlib import Path

try:  # POSIX
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]
try:  # Windows
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]

LOG = logging.getLogger(__name__)


class SessionStateUnavailable(OSError):
    """会话状态此刻不能安全写（读不到可信的状态 / 未来格式 / 跨进程锁拿不到）。

    是 `OSError`：调用方对「元数据写不进去」本来就按 `except OSError` 处理，正文照旧保存。
    """


_LOCK_WARNED = False


def _try_file_lock(fd: int) -> None:
    """非阻塞地拿文件锁；被别人占着抛 `BlockingIOError` / `PermissionError`。"""
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    elif msvcrt is not None:  # pragma: no cover - Windows
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:  # pragma: no cover
        raise OSError(errno.ENOSYS, "没有文件锁")


def release_file_lock(fd: int) -> None:
    """放掉 `acquire_file_lock` 拿到的锁。"""
    _unlock_and_close(fd)


def _unlock_and_close(fd: int) -> None:
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
        elif msvcrt is not None:  # pragma: no cover - Windows
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError as exc:  # pragma: no cover
        LOG.warning("会话状态文件锁释放失败（%s）", exc)
    finally:
        os.close(fd)


def _warn_lock_unsupported(why: str) -> None:
    """每个进程只记一次日志（不是每个请求一次）。"""
    global _LOCK_WARNED
    if not _LOCK_WARNED:
        _LOCK_WARNED = True
        LOG.warning("跨进程文件锁不可用，相关保存会失败而不是退回进程内锁（%s）", why)


def acquire_file_lock(path: Path, deadline: float) -> int:
    """拿 `path` 上的跨进程文件锁，回 fd。**失败即关门（fail closed）**。

    会话锁与 app 的槽位文档锁（`app._document_lock`，按条带分文件）共用这一份实现。
    只有「被别人占着」（EAGAIN / EACCES / EDEADLK）才重试，超过 `deadline`（`time.monotonic()` 刻度）
    抛 `SessionStateUnavailable`；锁文件打不开、文件系统不支持咨询锁（ENOLCK / EOPNOTSUPP / EINVAL…）、
    平台没有文件锁一律同样抛 `SessionStateUnavailable`——**绝不退回只有进程内的锁**：那样两个进程共用一个
    数据目录时会静默丢更新、互相覆盖。数据目录所在的文件系统不支持咨询锁 = 不支持的部署，保存会可见地失败。

    **先占排队位再等锁**（#2795）：轮询本身没有先来后到，放锁后立刻重新上锁的一方能让另一方一直等到超时。
    等锁的人占着 `_queue_path(path)`，放锁的人再来也得先排队，所以最多隔一次持锁就轮到。拿到锁就让出排队位。
    不认识排队位的旧版本同时开着时，互斥仍由 `path` 本身保证，只是没有先后。
    """
    queue_fd = _open_and_lock(_queue_path(path), deadline)
    try:
        return _open_and_lock(path, deadline)
    finally:
        _unlock_and_close(queue_fd)


def _queue_path(path: Path) -> Path:
    """`path` 的排队位。仍以 `.lock` 结尾：诊断包与数据搬迁按这个后缀跳过锁文件。"""
    return path.with_name(path.name.removesuffix(".lock") + ".queue.lock")


def _open_and_lock(path: Path, deadline: float) -> int:
    """打开 `path` 并轮询到拿住它的文件锁；失败的分类见 `acquire_file_lock`。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        _warn_lock_unsupported(f"锁文件打不开：{exc}")
        raise SessionStateUnavailable(f"锁文件打不开：{exc}") from exc
    while True:
        try:
            _try_file_lock(fd)
            return fd
        except OSError as exc:
            busy = exc.errno in (errno.EAGAIN, errno.EACCES, errno.EDEADLK) or isinstance(
                exc, (BlockingIOError, PermissionError)
            )
            if not busy:
                os.close(fd)
                _warn_lock_unsupported(f"这个文件系统 / 平台拒绝文件锁：{exc}")
                raise SessionStateUnavailable(f"文件锁不可用：{exc}") from exc
            if time.monotonic() >= deadline:
                os.close(fd)
                raise SessionStateUnavailable("文件锁被别的 Tavotto 进程占着，等待超时") from exc
            time.sleep(0.01)
