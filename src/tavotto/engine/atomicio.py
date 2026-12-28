"""原子落盘 —— Flask 父进程一侧**唯一**的文档类写入实现。

起始状态（2026-08-29）是九处各自手写的 `tmp + replace`：`app.py` 里四处、
`config.py` / `runspec.py` / `runtimeasset.py` / `locate.py` / `session_client.py` /
`nativehandoff.py` 各一处，而**最显眼的那次保存**（`POST /api/layouts/<name>`，
用户的「另存为」）根本没有 tmp，是直接 `write_text` 盖上去。九份实现里没有一份
同时做到：fsync、失败时清掉临时文件、返回结构化错误。

九份不是「重复代码」这么简单——它们的**行为不一样**，于是"保存是不是原子的"
这个问题在本仓库没有唯一答案。这个模块就是那个答案。

写入序列（对应 Prompt 02 §七）：

1. 同目录临时文件（跨设备 rename 不是原子的，必须同目录）；
2. 写入并 `flush`；
3. `os.fsync` 文件——`os.replace` 只保证「要么旧要么新」，不保证新内容已经
   离开页缓存；掉电时没有这一步会 replace 出一个**空文件**；
4. `os.replace` 原子替换；带版本的已有文档用保留原件的同卷交换，复核被换下的正文；
5. 目录 fsync（POSIX 上让「这个名字现在指向新 inode」本身落盘；Windows 上
   打不开目录，忽略）；
6. 失败清掉本次暂存并抛结构化错误。无法确认归属的原件留在同目录的恢复文件中。

**非有限数在序列化那一步就被挡下。** `json.dumps` 默认 `allow_nan=True`，
会写出 `NaN` / `Infinity` 这三个**不是 JSON 的**字面量：Python 自己读得回来，
浏览器的 `JSON.parse` 读不动。落进 `_autosave/<doc>.json` 的后果是这份文档在
前端表现为"读不出来"，静默退回本机兜底副本——用户看到的是"我的改动没了"，
而磁盘上那份文件看起来好端端的。所以判据放在写入边界上，**响亮地失败**，
而不是写一份没人能读的文件。（同一条规则 `patchspec.py` 已经在补丁线格式上
用了很久：规范化剔非有限值 + `allow_nan=False` 兜底，Rust 侧 `pyfloat.rs` 同款。）
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import stat
import sys
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import projectroot

#: 同一进程内并发写同一个路径时临时文件不能重名（外面的锁只保证同一份数据
#: 的顺序，不保证不同路径/不同调用点之间互斥）。
_SEQ_LOCK = threading.Lock()
_seq = 0


#: 这一族对外报出的全部稳定 code（`tests/test_error_codes.py` 的门禁直接读这个元组）。
#: 前五个是**阶段**（`AtomicWriteError.code`，消费方按它判断「replace 之前 / 之后」，不许变）；
#: 后三个是按 errno 归出的**原因**（`AtomicWriteError.public_code`，只给 HTTP 载荷用）。
ERROR_CODES = (
    "write_failed",
    "replace_failed",
    "mkdir_failed",
    "dir_fsync_failed",
    "non_finite_number",
    "disk_full",
    "folder_read_only",
    "file_locked",
)

#: 「磁盘满 / 配额满」的 errno。
_NO_SPACE_ERRNOS = frozenset({errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)})
#: 「这个位置不让写」的 errno：只读卷与没有权限。重试不会变好，用户要换位置或改权限。
_DENIED_ERRNOS = frozenset({errno.EROFS, errno.EACCES, errno.EPERM})
#: Windows 的「文件被别的进程占着」：ERROR_SHARING_VIOLATION / ERROR_LOCK_VIOLATION。
_WIN_BUSY = frozenset({32, 33})
#: 只有这三个阶段的失败才按 errno 归因；`dir_fsync_failed` 表示 replace 已经成功、内容已可见，
#: 换成「没存上」类的说法会撒谎（`scriptbackup` 也靠它区分「改了没落稳」与「没改」）。
_CLASSIFIED_STAGES = frozenset({"write_failed", "replace_failed", "mkdir_failed"})


def _why(exc: BaseException) -> str:
    """给 message 用的原因：errno 名 + 系统说明，**不含路径**（`str(OSError)` 会带 filename）。"""
    num = getattr(exc, "errno", None)
    name = errno.errorcode.get(num, "") if isinstance(num, int) else ""
    text = getattr(exc, "strerror", None) or type(exc).__name__
    return f"{name} {text}".strip()


def log_reason(exc: BaseException) -> str:
    """给日志用的写失败原因：`AtomicWriteError` 的阶段码（其它异常用类名）+ errno 名 + Windows 错误号。
    **不含路径与系统说明原文**——诊断包里的日志靠它分辨「被拦 / 被占 / 只读」，又不泄露用户目录。"""
    cause = (
        exc.__cause__ if isinstance(exc, AtomicWriteError) and exc.__cause__ is not None else exc
    )
    stage = exc.code if isinstance(exc, AtomicWriteError) else type(exc).__name__
    num, win = getattr(cause, "errno", None), getattr(cause, "winerror", None)
    parts = [
        stage,
        errno.errorcode.get(num, "") if isinstance(num, int) else "",
        f"winerror={win}" if isinstance(win, int) else "",
    ]
    return " ".join(x for x in parts if x)


def classify_oserror(stage: str, cause: BaseException | None) -> str:
    """阶段 + 真实原因 → 对外的稳定 code（`AtomicWriteError.public_code` 与不经它的少数端点共用）。"""
    if stage not in _CLASSIFIED_STAGES or not isinstance(cause, OSError):
        return stage
    num, win = cause.errno, getattr(cause, "winerror", None)
    if num in _NO_SPACE_ERRNOS:
        return "disk_full"
    if win in _WIN_BUSY:
        return "file_locked"
    if win == 5:
        # Windows 的 5（拒绝访问）既可能是「被占着」也可能是「没权限」，按阶段判：
        # 走到 replace 说明同目录的临时文件刚写成功（目录是可写的），拒绝只能来自目标
        # 被别的程序占着 / 只读属性——`retry_windows_replace` 同样当它是瞬时占用；
        # 在写临时文件 / 建目录时就被拒，是这个位置本身不让写。
        return "file_locked" if stage == "replace_failed" else "folder_read_only"
    if num in _DENIED_ERRNOS:
        return "folder_read_only"
    return stage


class AtomicWriteError(OSError):
    """写入失败的结构化形态。

    `code` 是**阶段**（write / replace / mkdir / dir_fsync）：`retry_windows_replace`、
    `scriptbackup`、`envdiag` 等消费方按它判断「replace 之前还是之后」，**不要改它的取值**。
    `public_code` 才是给 HTTP 层的稳定枚举：同一阶段的失败按真实原因（`__cause__` 的 errno）
    归成 `disk_full` / `folder_read_only` / `file_locked`，归不出来就是阶段本身。
    两者都不要去解析 message（它是给人看的，措辞会变，且不含路径）。
    """

    def __init__(self, code: str, message: str, path: Path) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path

    @property
    def public_code(self) -> str:
        return classify_oserror(self.code, self.__cause__)

    def as_payload(self) -> dict[str, str]:
        """给 `jsonify` 的载荷（不含路径——路径是本机信息，不进给前端的错误体）。"""
        return {"error": self.message, "code": self.public_code}


def unlink_owned(path: str | Path) -> None:
    """只供持写锁或独占本次临时文件的调用方使用。重试期间该名字不能转交给下一位。"""
    _retry_windows_sharing(lambda: os.unlink(path))


class _Gate:
    """同一个文件：几处可以同时读，替换要等读的都放手，读也要等替换做完。

    只管本进程自己的长读（备项目副本）与原子替换：Windows 上目标开着就换不上去。先等再换，不是失败了再试——
    重放写入会把别人刚写的新内容盖掉（ADR 0140 §九）。按文件名认，不解析路径：重名的至多多等一会儿。"""

    #: 等这么久还没轮到就照常往下走，由系统裁决；绝不把写入卡死
    WAIT_S = 10.0

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._readers: dict[str, int] = {}
        self._writers: dict[str, int] = {}

    @contextmanager
    def _hold(self, path, mine: dict[str, int], blockers: tuple[dict[str, int], ...]):
        key = os.path.basename(os.fspath(path)).casefold()
        with self._changed:
            self._changed.wait_for(lambda: not any(key in b for b in blockers), self.WAIT_S)
            mine[key] = mine.get(key, 0) + 1
        try:
            yield
        finally:
            with self._changed:
                mine[key] -= 1
                if not mine[key]:
                    del mine[key]
                self._changed.notify_all()

    def reading(self, path):
        return self._hold(path, self._readers, (self._writers,))

    def replacing(self, path):
        return self._hold(path, self._writers, (self._readers,))


_GATE = _Gate()
#: 要把用户的文件读上一阵子的地方（备项目副本）用它包住
reading = _GATE.reading


def retry_windows_replace(operation: Callable[[], object]) -> None:
    """Retry a replace blocked by a Windows read handle for up to 200 ms of backoff.

    Callers keep their write lock across attempts. A structured error counts
    only when the replace itself failed, before the new data became visible.
    """
    _retry_windows_sharing(operation)


def _retry_windows_sharing(operation: Callable[[], object]) -> None:
    for attempt in range(5):
        try:
            operation()
            return
        except OSError as exc:
            cause = exc
            if isinstance(exc, AtomicWriteError):
                if exc.code != "replace_failed":
                    raise
                cause = exc.__cause__
            if (
                not isinstance(cause, PermissionError)
                or getattr(cause, "winerror", None) not in (5, 32, 33)
                or attempt == 4
            ):
                raise
            time.sleep(0.05)


#: 只给 `read_bytes_during_replace` 判平台；测试改它，不去改全局的 `os.name`。
_WINDOWS = os.name == "nt"


def read_bytes_during_replace(path: str | Path) -> bytes:
    """读整份文件；Windows 上撞见 `os.replace` 正在换它的那一瞬，短暂重试（合计至多 200 ms）。

    `open()` 在那一瞬抛的 `PermissionError` 只有 errno 13、没有 winerror，和「真的没有权限」
    分不开，所以重试用完仍原样抛出，由调用方照旧处理。POSIX 上替换对读者是原子的，不重试。
    """
    for _attempt in range(4):
        try:
            return Path(path).read_bytes()
        except PermissionError:
            if not _WINDOWS:
                raise
            time.sleep(0.05)
    return Path(path).read_bytes()


def _next_tmp(path: Path) -> Path:
    global _seq
    with _SEQ_LOCK:
        _seq += 1
        n = _seq
    return path.with_name(f"{path.name}.{os.getpid()}.{n}.tmp")


#: `_next_tmp` 起的名字：`<目标文件名>.<pid>.<序号>.tmp`。回收只认这一种形状，
#: 别人放在同一目录里的 `*.tmp` 不归这里管。
_TMP_NAME = re.compile(r"^(?P<target>.+)\.(?P<pid>\d+)\.\d+\.tmp$")


def tmp_target(name: str) -> str | None:
    """`name` 是 `_next_tmp` 起的临时文件名时，回它要原子替换的目标文件名；否则 None。"""
    m = _TMP_NAME.match(name)
    return m.group("target") if m else None


#: 比这个年轻的临时文件一律不碰：一次原子写从建 tmp 到 replace 是毫秒级，一小时
#: 还没收尾的只可能是写它的进程已经死在半路（QA 2026-09-24 SCI-05-B2）。
ORPHAN_TMP_MIN_AGE_S = 3600
#: 过了这个年龄不再问 pid 死活：pid 会被复用，Windows 上也量不了存活。
ORPHAN_TMP_MAX_AGE_S = 24 * 3600


def _pid_alive(pid: int) -> bool | None:
    """`True` / `False`；量不了回 None（Windows 上 `os.kill(pid, 0)` 不是探测）。"""
    if os.name == "nt":
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


def reap_orphan_tmps(directory: Path, *, now: float | None = None) -> list[str]:
    """回收 `directory` 里被杀在 `os.replace` 之前的进程留下的临时文件，返回删掉的名字。

    `write_bytes` 的失败路径会清 tmp，但进程在第 1 步与第 4 步之间被杀（SIGKILL /
    断电 / 强退）时没有任何代码有机会跑，`<名字>.<pid>.<n>.tmp` 就永久留在盘上。
    判据两条腿：**年龄**（`ORPHAN_TMP_MIN_AGE_S` 之内一律不碰，正在写的那份
    不可能活这么久）+ **pid 已死**；过了 `ORPHAN_TMP_MAX_AGE_S` 只看年龄。
    尽力而为：读不动 / 删不掉都跳过，绝不让调用方因此失败。
    """
    now = time.time() if now is None else now
    removed: list[str] = []
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return removed
    for entry in entries:
        match = _TMP_NAME.match(entry.name)
        if match is None:
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            age = now - entry.stat(follow_symlinks=False).st_mtime
        except OSError:
            continue
        if age < ORPHAN_TMP_MIN_AGE_S:
            continue
        if age < ORPHAN_TMP_MAX_AGE_S and _pid_alive(int(match["pid"])) is not False:
            continue
        try:
            os.unlink(entry.path)
        except OSError:
            continue
        removed.append(entry.name)
    return removed


def _discard(tmp: Path) -> None:
    """清掉半成品。失败只可能是权限/竞态，此时抛出去会掩盖真正的错误。"""
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        pass


#: 「这个平台/文件系统没有目录 fsync 这一步」的 errno。**只有这一类可以忽略。**
#: 有些文件系统（部分网络盘、旧的 FAT 家族）对目录 fd 的 fsync 直接回
#: EINVAL/ENOTSUP —— 那是「这一步在这里不存在」，不是「这一步失败了」。
_DIR_FSYNC_UNSUPPORTED = {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}


def _fsync_dir(directory: Path) -> None:
    """目录项落盘。

    两个 `except` 挡的**不是同一件事**，所以处置也不同：

    * `os.open` 失败 —— Windows 上 `O_RDONLY` 打开一个目录直接报错，那里
      根本没有这一步，忽略；
    * `os.fsync` 失败 —— 真正的 I/O 错误意味着「这个名字现在指向新 inode」
      这件事**可能撑不过一次掉电**。以前这里一并 `pass` 掉了：调用方于是
      收到一个成功，而前端拿到成功就会把本机兜底副本删掉——用户手上从此
      只剩这一份可能没落盘的文件。ADR 0023 与 `src/tavotto/AGENTS.md` 写的
      是「失败清 tmp + 抛 `AtomicWriteError`」，这里要照做。

    注意此刻 `os.replace` **已经成功**：文件内容对任何读者都已经可见，抛出去
    是在说「落得不够牢」，不是「没写进去」。宁可让用户看到一次可重试的失败，
    也不要在一份可能丢的文件上说"已保存"（共享规则 §2 的第一条优先级）。
    """
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno not in _DIR_FSYNC_UNSUPPORTED:
            raise AtomicWriteError(
                "dir_fsync_failed", f"目录项落盘失败：{_why(exc)}", directory
            ) from exc
    finally:
        os.close(fd)


def fsync_file(path: Path) -> None:
    """把一个**已经写好**的文件内容落盘，不做 replace。失败原样抛 `OSError`。

    给「replace 由调用方自己做」的事务用（原图写回，issue #252）：调用方要在
    **碰任何目标之前**确认所有临时文件都落了盘，失败时才能干净地整体放弃。
    可写方式打开的理由同 `publish_file`：Windows 的 `os.fsync()` 只接受可写句柄。
    """
    with open(path, "rb+") as handle:
        os.fsync(handle.fileno())


def fsync_dir(directory: Path) -> None:
    """目录项落盘，给「落盘失败就整体放弃」的事务用（原图写回，issue #252）。

    与 `_fsync_dir` 的区别只在打开目录失败时：那里一律当「这个平台没有目录
    fsync」忽略；这里只在 Windows（确实打不开目录）忽略，POSIX 上打不开
    （不可读的目录、EIO……）原样抛 `OSError`——否则调用方以为名字已落盘，
    接着就去替换原图。fsync 本身失败照旧抛 `AtomicWriteError`（`OSError` 子类）。
    """
    if os.name == "nt":
        _fsync_dir(Path(directory))
        return
    # 同一个描述符打开即 fsync：不先「验证能打开」再交给会吞掉打开失败的
    # `_fsync_dir` 二次打开——两次打开之间的瞬时 EIO / 改名会让它静默返回。
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno not in _DIR_FSYNC_UNSUPPORTED:
            raise AtomicWriteError(
                "dir_fsync_failed", f"目录项落盘失败：{_why(exc)}", directory
            ) from exc
    finally:
        os.close(fd)


def dumps_json(obj: Any, *, indent: int | None = None) -> bytes:
    """序列化成 **RFC 8259 合法**的 JSON 字节。

    `allow_nan=False` 让 NaN / Infinity 在这里就抛 `ValueError`，
    而不是被写成非标准字面量交给下游。
    """
    try:
        text = json.dumps(obj, ensure_ascii=False, indent=indent, allow_nan=False)
    except ValueError as exc:
        raise AtomicWriteError(
            "non_finite_number",
            f"排版里含有无法保存的数值（NaN 或 ∞）：{exc}",
            Path("."),
        ) from exc
    return text.encode("utf-8")


def _stage_bytes(path: Path, data: bytes, mode: int | None) -> Path:
    """替换和排他新建共用一份已同步的同目录临时文件，避免嵌套后缀撑破 Windows 路径上限。"""
    # 项目根永远不由保存动作创建（B4）：根不在 / 不是同一个目录时抛 `ProjectFolderMissing`，一个字节都没写
    projectroot.check(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise AtomicWriteError("mkdir_failed", f"无法创建目录：{_why(exc)}", path) from exc

    # PID 可能复用。只清理本次排他创建的文件，遇到已占用的名字就取下一个序号。
    while True:
        tmp = _next_tmp(path)
        try:
            f = open(tmp, "xb")
            break
        except FileExistsError:
            continue
        except OSError as exc:
            raise AtomicWriteError("write_failed", f"写入失败：{_why(exc)}", path) from exc
    try:
        with f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except OSError as exc:
        _discard(tmp)
        raise AtomicWriteError("write_failed", f"写入失败：{_why(exc)}", path) from exc

    if mode is not None:
        try:
            os.chmod(tmp, mode)
        except OSError as exc:
            _discard(tmp)
            raise AtomicWriteError("write_failed", f"权限位设不上：{_why(exc)}", path) from exc
    return tmp


def write_bytes(path: Path, data: bytes, *, mode: int | None = None) -> None:
    """原子写字节。见模块文档的六步序列。

    `mode`：替换前把临时文件的权限位设成它（替换用户的脚本要保留原来的可执行位——临时文件按
    umask 建出来，直接 replace 会把 0755 变成 0644；ADR 0110 §五）。设不上就整次失败、原件未动。
    """
    path = Path(path)
    tmp = _stage_bytes(path, data, mode)
    try:
        with _GATE.replacing(path):
            os.replace(tmp, path)
    except OSError as exc:
        _discard(tmp)
        raise AtomicWriteError("replace_failed", f"替换失败：{_why(exc)}", path) from exc

    _fsync_dir(path.parent)


def _rename_exclusive(src: Path, dest: Path) -> None:
    """POSIX 卷不支持硬链接时，使用系统自己的 exclusive rename，绝不退成 replace。"""
    _posix_rename(src, dest, exchange=False)


def _posix_rename(src: Path, dest: Path, *, exchange: bool) -> None:
    """新建须排他，交换须保留目标。两者都不能退回无条件替换。"""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rename = getattr(libc, "renamex_np", None)
        flag = 2 if exchange else 4  # RENAME_SWAP / RENAME_EXCL
        arguments = (os.fsencode(src), os.fsencode(dest), flag)
        types = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    elif sys.platform.startswith("linux"):
        rename = getattr(libc, "renameat2", None)
        flag = 2 if exchange else 1  # RENAME_EXCHANGE / RENAME_NOREPLACE
        arguments = (-100, os.fsencode(src), -100, os.fsencode(dest), flag)  # AT_FDCWD
        types = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    else:
        rename = None
    if rename is None:
        raise OSError(errno.ENOTSUP, "requested atomic rename is unavailable", dest)
    rename.argtypes = types
    rename.restype = ctypes.c_int
    if rename(*arguments) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), dest)


def _publish_if_absent(src: Path, dest: Path, *, directory: bool = False) -> None:
    if sys.platform == "win32":
        # Windows rename refuses an existing destination, including on volumes
        # without hard links. POSIX rename has different, destructive semantics.
        os.rename(src, dest)
        return
    if directory:
        # Directories cannot be hard-linked. Keep the same native no-clobber
        # rename authority instead of trying a link or a destructive rename.
        _rename_exclusive(src, dest)
        return
    try:
        os.link(src, dest)
    except OSError as exc:
        if exc.errno not in {errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM}:
            raise
        _rename_exclusive(src, dest)


def _commit_new_file(tmp: Path, dest: Path) -> None:
    """同步后的文件只发布一次。即使同名写者已经胜出，也要同步目录。"""
    collision = None
    try:
        _publish_if_absent(tmp, dest)
    except FileExistsError as exc:
        collision = exc
    except OSError as exc:
        raise AtomicWriteError("replace_failed", f"原子新建失败：{_why(exc)}", dest) from exc
    try:
        fsync_dir(dest.parent)
    except AtomicWriteError:
        raise
    except OSError as exc:
        raise AtomicWriteError("dir_fsync_failed", f"目录项落盘失败：{_why(exc)}", dest) from exc
    if collision is not None:
        raise collision


def write_bytes_if_absent(path: Path, data: bytes, *, mode: int | None = None) -> None:
    """完整字节落盘后原子新建目标；已存在则原样抛 ``FileExistsError``。

    与 ``write_bytes`` 共用同目录临时文件的准备步骤。发布使用 no-clobber
    rename/link。无此文件系统能力时失败，绝不 exists→replace 或暴露半文件。
    已存在也同步目录：同名并发写者可能才发布，还没有完成自己的目录 fsync。
    调用方必须校验已存在文件，不能把 FileExistsError 当成内容相同。
    """
    path = Path(path)
    tmp = _stage_bytes(path, data, mode)
    try:
        _commit_new_file(tmp, path)
    finally:
        _discard(tmp)


def publish_file(tmp: Path, dest: Path) -> None:
    """把一个**已经写好**的临时文件原子地放到最终位置。

    `write_bytes` 管的是"内容在内存里"的情况；导出不是——PDF/PNG 是渲染后端
    直接 `save()` 到一个路径上的，字节从来没经过我们的手。那条路径上仍然要有
    同一份纪律：先 fsync 文件本身（`os.replace` 只保证"要么旧要么新"，不保证
    新内容已经离开页缓存），再 replace，再 fsync 目录。

    临时文件必须与目标**同一个目录**（跨设备 rename 不是原子的）。失败时临时
    文件被清掉——导出目录里绝不留半个文件（共享规则 §8：输出失败不得留下
    半文件）。
    """
    tmp = Path(tmp)
    dest = Path(dest)
    try:
        projectroot.check(dest)
    except projectroot.ProjectFolderMissing:
        _discard(tmp)
        raise
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        _discard(tmp)
        raise AtomicWriteError("mkdir_failed", f"无法创建目录：{_why(exc)}", dest) from exc
    # **必须以可写方式打开。** Windows 上 `os.fsync()` 走 MSVCRT 的 `_commit()`，
    # 而它只接受**可写**句柄：对一个 `O_RDONLY` 的 fd 调用直接回
    # `[Errno 9] Bad file descriptor`。POSIX 上只读 fd 照样 fsync 得了，
    # 所以这条缺陷在 mac/Linux 上**一次都不会现形**——它是在合并队列的
    # Windows 那条腿上第一次被看见的，形态是**每一次导出全失败**
    # （70 条用例连带红，打包版冒烟里 `POST /api/export` 直接 500）。
    # `write_bytes()` 没撞上它，是因为那边 fsync 的是 `open(tmp,"wb")` 的可写 fd。
    try:
        handle = open(tmp, "rb+")
    except OSError as exc:
        _discard(tmp)
        raise AtomicWriteError("write_failed", f"临时文件读不出来：{_why(exc)}", dest) from exc
    try:
        os.fsync(handle.fileno())
    except OSError as exc:
        handle.close()
        _discard(tmp)
        raise AtomicWriteError("write_failed", f"临时文件落盘失败：{_why(exc)}", dest) from exc
    else:
        handle.close()
    _publish_staged(tmp, dest)


def _publish_staged(tmp: Path, dest: Path) -> None:
    try:
        with _GATE.replacing(dest):
            os.replace(tmp, dest)
    except OSError as exc:
        _discard(tmp)
        raise AtomicWriteError("replace_failed", f"替换失败：{_why(exc)}", dest) from exc
    _fsync_dir(dest.parent)


def publish_file_if_absent(tmp: Path, dest: Path) -> None:
    """封口临时文件原子新建目标；碰撞原样抛 FileExistsError，不替换已有字节。

    与 write_bytes_if_absent 共用 no-clobber 发布权威，避免把大文件读回内存。
    临时文件必须与目标同目录且不是目标自身；所有正常失败均清理本次临时文件。
    """
    tmp, dest = Path(tmp), Path(dest)
    if tmp.resolve() == dest.resolve() or tmp.parent.resolve() != dest.parent.resolve():
        raise ValueError("临时文件必须与目标不同名并在同一个目录")
    try:
        projectroot.check(dest)
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise AtomicWriteError("mkdir_failed", f"无法创建目录：{_why(exc)}", dest) from exc
        try:
            fsync_file(tmp)
        except OSError as exc:
            raise AtomicWriteError("write_failed", f"临时文件落盘失败：{_why(exc)}", dest) from exc
        _commit_new_file(tmp, dest)
    finally:
        _discard(tmp)


def publish_directory_if_absent(tmp: Path, dest: Path) -> None:
    """将本次独有的真实目录排他发布为同父、不同名的新目录。

    调用方须先受检复制并 fsync 每个文件和子目录，并在整个调用期间独占
    staging 目录；这里不遍历内容、不跟随源 symlink/reparse、不删除目录。
    先同步 staging 目录，沿原 no-clobber 权威发布，再同步父目录。碰撞原样
    抛 FileExistsError。发布后的父目录 fsync 失败时目标可能已经存在，调用方
    不得把异常当成「尚未发布」或自动回删目标；本次 stage 清理由其所有者负责。
    """
    tmp, dest = Path(tmp), Path(dest)
    if tmp.name in {"", ".", ".."} or dest.name in {"", ".", ".."}:
        raise ValueError("临时目录与目标必须是不同名的同父目录")
    tmp = tmp.parent.resolve() / tmp.name
    dest = dest.parent.resolve() / dest.name
    if tmp == dest or tmp.parent != dest.parent:
        raise ValueError("临时目录与目标必须是不同名的同父目录")
    projectroot.check(dest)

    def directory_identity():
        try:
            info = tmp.lstat()
        except OSError as exc:
            raise AtomicWriteError("write_failed", f"临时目录无法读取：{_why(exc)}", tmp) from exc
        if (
            not stat.S_ISDIR(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        ):
            raise ValueError("临时目录必须是真实目录，不能是链接或 reparse point")
        return info.st_dev, info.st_ino

    identity = directory_identity()
    try:
        fsync_dir(tmp)
    except AtomicWriteError:
        raise
    except OSError as exc:
        raise AtomicWriteError("dir_fsync_failed", f"目录项落盘失败：{_why(exc)}", tmp) from exc
    if directory_identity() != identity:
        raise AtomicWriteError("replace_failed", "临时目录在发布前被替换", tmp)
    try:
        _publish_if_absent(tmp, dest, directory=True)
    except FileExistsError:
        raise
    except OSError as exc:
        raise AtomicWriteError("replace_failed", f"目录原子新建失败：{_why(exc)}", dest) from exc
    try:
        fsync_dir(dest.parent)
    except AtomicWriteError:
        raise
    except OSError as exc:
        raise AtomicWriteError(
            "dir_fsync_failed", f"目录项落盘失败：{_why(exc)}", dest.parent
        ) from exc


class RevisionUnreadable(Exception):
    """替换前无法核对内容。读失败不能当成文件已被删除。"""


class RevisionChanged(Exception):
    """调用方最初看到的文件在准备写入期间又变了。"""

    def __init__(self, path: Path | None, observed: str | None):
        self.path = path
        self.observed = observed


@dataclass(frozen=True)
class ExpectedRevision:
    """显式保护调用方已核对的文件。值为 None 表示只能新建，不能覆盖。"""

    value: str | None

    @staticmethod
    def observe(path: Path | None) -> str | None:
        try:
            return existing_revision(path) if path is not None else None
        except OSError as exc:
            raise RevisionUnreadable() from exc

    def check(self, path: Path | None) -> None:
        observed = self.observe(path)
        if self.value != observed:
            raise RevisionChanged(path, observed)


class DocumentRecoveryRequired(Exception):
    """已发布或系统可能已移动原件，不能报「原文件完好」或自动重试。"""


def _reserve_recovery_file(parent: Path) -> Path:
    """排他占名，崩溃后即使原文在这里，也不匹配可回收的 PID 临时文件。"""
    import tempfile

    fd, name = tempfile.mkstemp(prefix="recover-", suffix=".bak", dir=parent)
    os.close(fd)
    return Path(name)


def _replace_with_backup(src: Path, dest: Path, retained: Path) -> None:
    import ctypes
    from ctypes import wintypes

    replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
    replace.argtypes = (
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.LPVOID,
    )
    replace.restype = wintypes.BOOL
    if not replace(str(dest), str(src), str(retained), 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())


def _exchange_document(src: Path, dest: Path) -> Path:
    """返回刚才被换下来的那份。只在文档锁内用于已有文件的受保护更新。"""
    if sys.platform != "win32":
        _posix_rename(src, dest, exchange=True)
        return src

    try:
        retained = _reserve_recovery_file(dest.parent)
    except OSError as exc:
        raise AtomicWriteError("write_failed", f"准备暂存失败：{_why(exc)}", dest) from exc
    try:
        _replace_with_backup(src, dest, retained)
    except OSError as exc:
        # ReplaceFileW 的 1177 (ERROR_UNABLE_TO_MOVE_REPLACEMENT_2) 表示原件
        # 已被移到备份名。既不能当成占用重试，也不能把备份当成空占位清理。
        if getattr(exc, "winerror", None) == 1177:
            raise DocumentRecoveryRequired() from exc
        _discard(retained)
        raise
    return retained


def _regular_document(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _settle_document(retained: Path, path: Path, original: str, data: bytes) -> None:
    """只丢弃确认为原基线或本次写入的副本。恢复最多一次，不能覆盖后来的第三方版本。"""
    try:
        regular = _regular_document(retained)
        displaced = existing_revision(retained) if regular else None
        if displaced == original:
            retained.unlink()
            return
        # 另一程序比本次更新抢先了。若又有人写入，保留被换下的版本，不能再抢回文件名。
        if not _regular_document(path) or path.read_bytes() != data:
            raise DocumentRecoveryRequired()
        if not regular and sys.platform == "win32":
            raise DocumentRecoveryRequired()
        later = _exchange_document(retained, path)
        if not _regular_document(later) or later.read_bytes() != data:
            raise DocumentRecoveryRequired()
        later.unlink()
    except OSError as exc:
        raise DocumentRecoveryRequired() from exc
    if not regular:
        raise RevisionUnreadable()
    raise RevisionChanged(path, displaced)


def _update_document(tmp: Path, path: Path, expected: ExpectedRevision, data: bytes) -> None:
    """换下来的内容才是发布当刻的事实。发布后出错不得进入占用重试。"""
    assert expected.value is not None
    if sys.platform != "win32":
        # 交换成功后原件会出现在 src 处。先把我们自己的临时文件改成安全保留的名字。
        try:
            src = _reserve_recovery_file(path.parent)
            try:
                os.replace(tmp, src)
            except OSError:
                _discard(src)
                raise
        except OSError as exc:
            _discard(tmp)
            raise AtomicWriteError("write_failed", f"准备暂存失败：{_why(exc)}", path) from exc
        tmp = src
    try:
        try:
            if not _regular_document(path):
                raise RevisionUnreadable()
        except FileNotFoundError:
            raise RevisionChanged(path, None) from None
        except OSError as exc:
            raise RevisionUnreadable() from exc
        expected.check(path)
    except (RevisionUnreadable, RevisionChanged):
        _discard(tmp)
        raise
    try:
        retained = _exchange_document(tmp, path)
    except (AtomicWriteError, DocumentRecoveryRequired):
        _discard(tmp)
        raise
    except FileNotFoundError as exc:
        _discard(tmp)
        raise RevisionChanged(path, expected.observe(path)) from exc
    except OSError as exc:
        _discard(tmp)
        raise AtomicWriteError("replace_failed", f"替换失败：{_why(exc)}", path) from exc
    # 目录同步失败同样不能授权重放。尤其不能盖掉「另有外部版本待恢复」的提示。
    problem = None
    try:
        _settle_document(retained, path, expected.value, data)
    except (RevisionUnreadable, RevisionChanged, DocumentRecoveryRequired) as exc:
        problem = exc
    try:
        _fsync_dir(path.parent)
    except AtomicWriteError as exc:
        if isinstance(problem, DocumentRecoveryRequired):
            raise problem from exc
        raise
    if problem is not None:
        raise problem


def write_document_bytes(path: Path, data: bytes, expected: ExpectedRevision | None) -> None:
    """调用方持文档锁。新建排他发布，更新紧挨替换前重核基线。"""
    if expected is None:
        write_bytes(path, data)
        return
    if expected.value is None:
        try:
            write_bytes_if_absent(path, data)
        except FileExistsError as exc:
            raise RevisionChanged(path, expected.observe(path)) from exc
        return
    tmp = _stage_bytes(path, data, None)
    _update_document(tmp, path, expected, data)


def write_json(
    path: Path,
    obj: Any,
    *,
    indent: int | None = None,
    expected: ExpectedRevision | None = None,
) -> str:
    """原子写 JSON，成功后返回**本次写入字节**的修订号。

    序列化在**碰磁盘之前**完成——载荷有问题时原文件一字未动。修订号从同一份
    字节计算，不读回路径：写完后别的进程可能已经替换了文件。
    """
    path = Path(path)
    data = dumps_json(obj, indent=indent)
    write_document_bytes(path, data, expected)
    return revision_of(data)


def revision_of(data: bytes) -> str:
    """这段字节的修订号。**hash 只有这一个实现**——路径版与字节版分头写一遍，
    迟早会有一处改了另一处没改，而那时两个修订号会静默地对不上。"""
    return hashlib.sha256(data).hexdigest()[:32]


def content_revision(path: Path) -> str | None:
    """文件的内容修订号；文件不存在或读不出来返回 `None`。

    **只取内容 hash，不掺 mtime。** 修订号回答的是"内容变了没有"，而 mtime
    回答的是"文件被动过没有"——把 mtime 拌进去，一次 `touch`、一次
    从备份原样恢复、一次跨机器拷贝都会变出一个新修订号，于是外部修改检测
    （Prompt 03）会对着一份**逐字节相同**的文件报冲突。要"被动过没有"就单独
    去 `stat`，别把两个维度揉成一个数。
    """
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    return revision_of(data)


def existing_revision(path: Path) -> str | None:
    """写之前判冲突用的修订号：**只有文件不存在才是 `None`**，存在却读不出来就抛 `OSError`。

    `content_revision()` 把两者揉成一个 `None`，给「显示当前修订号」用没问题；给写入判据用
    就是一个洞——`_revision_conflict` 对 `None` 的解释是「文件被删了，放行重建」，于是一份
    读不出来（mode 000、被别的程序独占）却能被替换的文件，会在没人核对过它内容的情况下被整份
    盖掉。读不出来 = 不知道那里是什么，调用方必须拒写。
    """
    try:
        data = Path(path).read_bytes()
    except FileNotFoundError:
        return None
    return revision_of(data)
