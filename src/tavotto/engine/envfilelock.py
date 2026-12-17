"""一个 Python 环境的**跨进程**改动锁（Agent 工具对齐 ADR 第 2 期）。

`envlease` 是进程内的表：桌面的修复会话与宿主（MCP 进程）里的修复会话各有一张，彼此看不见，两边可以同时往同一个环境里 pip。
这里补一把按环境路径的文件锁（POSIX `flock` / Windows `msvcrt.locking`，非阻塞），进程退出或崩溃由系统释放，不会留下死锁。
`pool.mutating_environment` 进入时取、退出时放——所有往环境里写包的路径（修复工具、依赖准备）因此共用这一把。

拿不到锁 = 另一个进程正在改这个环境：抛 `envlease.EnvironmentBusy(environment_mutating)`，调用方照原来「环境忙」处理。
锁文件建不出来（只读盘、权限）时**放行**：这把锁是额外的保护，不能反过来让修复整体不可用。纯标准库。
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from pathlib import Path

from . import envlease

#: 锁文件所在子目录（数据目录下）
LOCK_DIR = "env-locks"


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
        os.close(fd)
        raise envlease.EnvironmentBusy(
            "另一个 Tavotto 进程正在改这个环境，请等它结束再试。",
            code=envlease.ENVIRONMENT_MUTATING,
        )
    try:
        yield
    finally:
        _unlock(fd)
        os.close(fd)
