"""脚本运行用的项目副本（ADR 0255 第一、二期）：每次运行一份、独占到运行进程退出，**不放回**；退出后留作下次增量同步的底子。

运行进程整个以副本为项目根，上报的脚本 / 输入 / 产物本来就是相对路径，不用另做映射；少数绝对路径由
`Replica.to_project` 换回原项目。

* **正在用的副本谁也不改**：已打开的图在编辑、延迟读取、导出时还会读它。
* **够不着就不用副本**：超过体量上限、磁盘不足、有链接或读不了的文件、复制途中源文件变了——`create` 抛 `ReplicaUnavailable`，
  调用方按今天的安全运行走。宁可不用，也不给脚本一份缺东西的项目。
* 副本里是用户的数据：只在 `data_dir()` 下，不进诊断包。

纯标准库（Flask 父进程的 import 链）。
"""

from __future__ import annotations

import ctypes
import os
import shutil
import stat
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import config, execspec, longpath, procalive, projectcopy

ENV_SWITCH = "TAVOTTO_PROJECT_COPY"
DIRNAME = "project_replicas"
#: 副本之外至少还要留这么多空间
FREE_MARGIN = 1024**3
COPY_THREADS = 8
#: 看之前这么久以内动过的文件，时间戳认不出紧接着的又一次改动（文件时间最粗的有 2 秒）：下次一律重拷
FRESH_NS = 2 * 10**9
#: 空闲副本至多留几份（ADR 0255 §七）
MAX_IDLE = 2
#: 不进副本：版本库、环境与缓存。虚拟环境用原来那一份的解释器
SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        ".tox",
        ".ipynb_checkpoints",
    }
)
SKIP_FILES = frozenset({".DS_Store", "Thumbs.db"})

REASON_TOO_LARGE = "too_large"
REASON_NO_SPACE = "no_space"
REASON_LINK = "link"
REASON_UNREADABLE = "unreadable"
REASON_CHANGED = "changed_during_copy"
REASON_FAILED = "copy_failed"


def enabled() -> bool:
    """第四期之前默认关；`TAVOTTO_PROJECT_COPY=1` 打开。"""
    return os.environ.get(ENV_SWITCH, "").strip().lower() in ("1", "true", "yes", "on")


class ReplicaUnavailable(Exception):
    """这次不用副本。`reason` 是闭集，不含路径。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


#: (大小, 修改时间, ctime, inode)。前两项是内容的判据，后两项只用来认出「动过又拨回去」
Identity = tuple[int, int, int, int]


def _identity(st: os.stat_result) -> Identity:
    return (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)


def _is_env_dir(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "pyvenv.cfg"))


def _is_link(entry: os.DirEntry) -> bool:
    # Windows 的目录联接不算 symlink，但同样会把读写带到项目外
    return entry.is_symlink() or (hasattr(entry, "is_junction") and entry.is_junction())


def scan(root: str, *, everything: bool = False) -> tuple[list[str], dict[str, Identity]]:
    """`(目录, {文件: 身份})`，都相对 `root`。有链接、读不了、超上限就抛。`everything` 用来看副本自己：什么都不跳过。"""
    dirs: list[str] = []
    files: dict[str, Identity] = {}
    total = 0
    stack = [""]
    while stack:
        rel_dir = stack.pop()
        try:
            with os.scandir(os.path.join(root, rel_dir) if rel_dir else root) as it:
                for entry in it:
                    rel = os.path.join(rel_dir, entry.name)
                    if _is_link(entry):
                        if entry.name in SKIP_DIRS and not everything:
                            continue
                        raise ReplicaUnavailable(REASON_LINK)
                    if entry.is_dir(follow_symlinks=False):
                        if not everything and (entry.name in SKIP_DIRS or _is_env_dir(entry.path)):
                            continue
                        dirs.append(rel)
                        stack.append(rel)
                        continue
                    if entry.name in SKIP_FILES and not everything:
                        continue
                    st = os.stat(entry.path, follow_symlinks=False)
                    if not stat.S_ISREG(st.st_mode):
                        raise ReplicaUnavailable(REASON_UNREADABLE)
                    files[rel] = _identity(st)
                    total += st.st_size
                    if len(files) > projectcopy.MAX_FILES or total > projectcopy.MAX_BYTES:
                        raise ReplicaUnavailable(REASON_TOO_LARGE)
        except OSError as exc:
            raise ReplicaUnavailable(REASON_UNREADABLE) from exc
    return dirs, files


@dataclass
class Replica:
    project: Path
    root: Path
    #: 同步完那一刻的 `{相对路径: (源身份, 副本身份)}`：下次增量同步的对账表，也是第三期放回时的基线
    synced: dict[str, tuple[Identity, Identity]] = field(repr=False)
    #: 建它时的副本总目录。删除前拿它核对，不现算：数据目录中途换了也只删自己建的那份
    home: Path = field(repr=False)
    #: 已交还或已删。一份只能交还一次：再交一次时它可能已经借给别的运行了
    done: bool = field(default=False, init=False, repr=False)

    def to_project(self, text: str) -> str:
        """把一段文字里的副本路径换回原项目路径（两种斜杠都认）。"""
        root, project = str(self.root), str(self.project)
        text = text.replace(root, project)
        return text.replace(root.replace("\\", "/"), project.replace("\\", "/"))

    def map_back(self, value):
        """把一份 JSON 值里的副本路径换回原项目（键不动：协议的键不是路径）。"""
        if isinstance(value, str):
            return self.to_project(value)
        if isinstance(value, list):
            return [self.map_back(v) for v in value]
        if isinstance(value, dict):
            return {k: self.map_back(v) for k, v in value.items()}
        return value

    def input_declaration(self, candidate: dict) -> dict:
        """声明过的输入换成副本里的那一份：脚本读的是它。项目外的改指目标、副本里没有的文件不动。"""
        project = os.path.realpath(self.project)

        def inside(path: str) -> str:
            try:
                rel = os.path.relpath(os.path.realpath(path), project)
            except ValueError:  # Windows 上不同盘
                return path
            if rel == os.pardir or rel.startswith(os.pardir + os.sep):
                return path
            copied = os.path.join(self.root, rel)
            return copied if os.path.isfile(copied) else path

        return {
            **candidate,
            "script_path": inside(candidate["script_path"]),
            "files": [{**row, "path": inside(row["path"])} for row in candidate["files"]],
        }

    @property
    def token(self) -> str:
        """这份副本独有的目录名：先在原文里找它，没有就不必逐项换路径。"""
        return self.root.parent.name

    def execution_spec(self, spec):
        """`spec` 的执行版：根与工作目录换到副本。原 `spec` 是身份（回执、监听、授权），一字不动。"""
        # 会话沙盒档也在副本的脚本目录里跑：副本本身就是隔离，不必再让脚本看见一个空目录
        mode = execspec.CWD_PROJECT if spec.cwd_mode == execspec.CWD_SANDBOX else spec.cwd_mode
        root = str(self.root)
        cwd = execspec.run_cwd(root, spec.target, mode) or root
        return replace(spec, project_root=root, cwd=cwd, cwd_mode=mode)

    def is_current(self) -> bool:
        """原项目是否还和备好它时一样。"""
        try:
            _, files = scan(longpath.long(self.project))
        except ReplicaUnavailable:
            return False
        return _content(files) == {rel: pair[0][:2] for rel, pair in self.synced.items()}

    def discard(self) -> None:
        """删掉这一份。删不掉就抛，由调用方留待下次 `sweep`。"""
        holder = self.root.parent
        if holder.parent != self.home:
            raise ValueError("Not a project replica")
        shutil.rmtree(longpath.long(holder))


def base_dir() -> Path:
    return Path(os.path.realpath(config.data_dir())) / DIRNAME


_swept = False


def sweep() -> int:
    """删掉属主进程已不在的副本（上次崩溃或被强杀留下的），回删了几份。量不清属主死活的一律留着。"""
    removed = 0
    try:
        holders = list(os.scandir(longpath.long(base_dir())))
    except OSError:
        return 0
    for entry in holders:
        pid = entry.name.partition("-")[0]
        if not pid.isdigit() or _is_link(entry) or procalive.pid_alive(int(pid)) is not False:
            continue
        try:
            shutil.rmtree(entry.path)
            removed += 1
        except OSError:
            pass  # 还被占着：下次启动再来
    return removed


def _sweep_once() -> None:
    global _swept
    if not _swept:
        _swept = True
        sweep()


def _copy_file(src: str, dst: str) -> None:
    if _CLONE is None or _CLONE(os.fsencode(src), os.fsencode(dst), _CLONE_NOFOLLOW) != 0:
        shutil.copy2(src, dst, follow_symlinks=False)  # 跨卷、文件系统不支持：照常复制
    # 只读的原件拷过来也只读；脚本要能改写自己的副本
    os.chmod(dst, os.stat(dst).st_mode | stat.S_IWUSR)


def _load_clone():
    """macOS 的 `clonefile`：同一卷上写时复制，不搬数据。别的平台回 None。"""
    if sys.platform != "darwin":
        return None
    try:
        fn = ctypes.CDLL(None, use_errno=True).clonefile
        fn.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32)
        fn.restype = ctypes.c_int
        return fn
    except (OSError, AttributeError):
        return None


_CLONE_NOFOLLOW = 1
_CLONE = _load_clone()


def _content(files: dict[str, Identity]) -> dict[str, tuple[int, int]]:
    return {rel: ident[:2] for rel, ident in files.items()}


def _remove_file(path: str) -> None:
    try:
        os.unlink(path)
    except PermissionError:
        os.chmod(path, stat.S_IWUSR)  # Windows 上只读文件删不掉
        os.unlink(path)


def _look(src: Path) -> tuple[list[str], dict[str, Identity]]:
    """看一遍原项目。刚动过的文件记成「下次必不相等」的身份（内容两项照实）。"""
    since = time.time_ns() - FRESH_NS
    dirs, files = scan(longpath.long(src))
    return dirs, {
        rel: (ident[0], ident[1], -1, -1) if max(ident[1], ident[2]) >= since else ident
        for rel, ident in files.items()
    }


def _sync(src: Path, root: Path, source, known: dict[str, tuple[Identity, Identity]]):
    """让 `root` 与 `src` 逐文件一致，回新的对账表。

    `known` 是上次同步完的 `{相对路径: (源身份, 副本身份)}`：两边都没动过的才留着不拷。副本里被上一个脚本改过、删过、
    多出来的，因此都会复原——身份含 ctime，改完再把修改时间拨回去也认得出（Windows 的 ctime 是创建时间，认不出这一种）。"""
    dirs, files = source
    have_dirs, have = scan(longpath.long(root), everything=True) if known else ([], {})
    keep = {
        rel
        for rel, ident in files.items()
        if rel in have and ident[2] != -1 and known.get(rel) == (ident, have[rel])
    }
    for rel in have:
        if rel not in keep:
            _remove_file(longpath.long(root / rel))
    wanted = set(dirs)
    for rel in sorted(have_dirs, key=len, reverse=True):
        if rel not in wanted:
            os.rmdir(longpath.long(root / rel))
    for rel in dirs:
        os.makedirs(longpath.long(root / rel), exist_ok=True)
    todo = [rel for rel in files if rel not in keep]
    need = sum(files[rel][0] for rel in todo)
    if shutil.disk_usage(root).free < need + FREE_MARGIN:
        raise ReplicaUnavailable(REASON_NO_SPACE)
    with ThreadPoolExecutor(COPY_THREADS) as threads:
        list(
            threads.map(
                lambda rel: _copy_file(longpath.long(src / rel), longpath.long(root / rel)), todo
            )
        )
    now_dirs, now = scan(longpath.long(src))
    if set(now_dirs) != wanted or _content(now) != _content(files):
        raise ReplicaUnavailable(REASON_CHANGED)
    # 留着的刚核对过，只补看新拷的；少扫一遍整份副本
    return {
        rel: (
            ident,
            have[rel]
            if rel in keep
            else _identity(os.stat(longpath.long(root / rel), follow_symlinks=False)),
        )
        for rel, ident in files.items()
    }


_idle_lock = threading.Lock()
#: 用完、等着下次增量同步的副本，最近用过的在后
_idle: list[Replica] = []


def _take_idle(src: Path, home: Path) -> Replica | None:
    with _idle_lock:
        for i in range(len(_idle) - 1, -1, -1):
            if _idle[i].project == src and _idle[i].home == home:
                return _idle.pop(i)
    return None


def _drop(replicas) -> None:
    for old in replicas:
        try:
            old.discard()
        except (OSError, ValueError):
            pass  # 删不掉的留给下次启动的 `sweep`


def drop_idle() -> None:
    with _idle_lock:
        olds = _idle[:]
        _idle.clear()
    _drop(olds)


def release(replica: Replica) -> None:
    """运行进程**确认退出**后交还：留作下次增量同步的底子，超出 `MAX_IDLE` 份的删掉。"""
    with _idle_lock:
        if replica.done:
            return
        replica.done = True
        _idle.append(replica)
        olds = _idle[:-MAX_IDLE]
        del _idle[:-MAX_IDLE]
    _drop(olds)


def create(project: str | os.PathLike) -> Replica:
    """给一次运行备一份完整、独占的副本；有同一项目的空闲副本就只补差异。备不成抛 `ReplicaUnavailable`，不留残缺目录。"""
    src = Path(os.path.realpath(project))
    base = base_dir()
    if base.is_relative_to(src):
        raise ReplicaUnavailable(REASON_FAILED)  # 数据目录在项目里：会把副本复制进副本
    _sweep_once()
    source = _look(src)
    old = _take_idle(src, base)
    if old is not None:
        try:
            return replace(old, synced=_sync(src, old.root, source, old.synced))
        except (ReplicaUnavailable, OSError) as exc:
            # 旧底子用不了（脚本在里面留了链接、文件被占着……）：删掉，重建一份完整的
            _drop([old])
            if isinstance(exc, ReplicaUnavailable) and exc.reason == REASON_CHANGED:
                raise
    try:
        return _create_full(src, base, source)
    except ReplicaUnavailable as exc:
        if exc.reason != REASON_NO_SPACE or not _idle:
            raise
    drop_idle()  # 磁盘不够：先让出空闲副本再试一次
    return _create_full(src, base, source)


def _create_full(src: Path, base: Path, source) -> Replica:
    holder = base / f"{os.getpid()}-{uuid.uuid4().hex[:12]}"
    # 末级沿用项目文件夹的名字：脚本常拿它当标题或输出名
    root = holder / (src.name or "project")
    try:
        root.mkdir(parents=True, mode=0o700)
        synced = _sync(src, root, source, {})
    except ReplicaUnavailable:
        shutil.rmtree(longpath.long(holder), ignore_errors=True)
        raise
    except OSError as exc:
        shutil.rmtree(longpath.long(holder), ignore_errors=True)
        raise ReplicaUnavailable(REASON_FAILED) from exc
    return Replica(project=src, root=root, synced=synced, home=base)


# ---------------------------------------------------------------- 在池锁外备好


class Deferred(Exception):
    """持着池锁、副本还没备好：出锁 `Slot.prepare()` 之后再来（与 `launcher.CaptureDeferred` 同一套路）。"""


class Slot:
    """一次取会话用的副本位：锁外 `prepare`，锁内由 worker 构造经 `obtain` 取走。"""

    def __init__(self):
        self._replica: Replica | None = None
        self._refused: ReplicaUnavailable | None = None
        self._taken = False

    def reset(self) -> None:
        """重来一次：下一个构造要重新在锁外备。"""
        self.close()
        self._taken = False

    def prepare(self, project) -> None:
        self.reset()
        self._refused = None
        try:
            self._replica = create(project)
        except ReplicaUnavailable as exc:
            self._refused = exc

    def refuse(self, reason: str) -> None:
        """这次取会话不再用副本。"""
        self.close()
        self._refused = ReplicaUnavailable(reason)

    def take(self, project) -> Replica:
        if self._refused is not None:
            raise self._refused
        if self._replica is None:
            if self._taken:
                # 起进程失败后当场换另一条控制面：上一份已删，罕见，就地再备，不为它整个重来
                return create(project)
            raise Deferred()
        replica, self._replica, self._taken = self._replica, None, True
        return replica

    def close(self) -> None:
        replica, self._replica = self._replica, None
        if replica is not None:
            release(replica)


_local = threading.local()


@contextmanager
def using(slot: Slot):
    outer = getattr(_local, "slot", None)
    _local.slot = slot
    try:
        yield
    finally:
        _local.slot = outer


def obtain(project) -> Replica:
    """worker 构造取副本的唯一入口：有副本位就只从那里取，没有（不经池直接构造）就当场备一份。"""
    slot = getattr(_local, "slot", None)
    return create(project) if slot is None else slot.take(project)
