"""脚本运行用的项目副本（ADR 0255 第一期）：每次运行一份、独占到运行进程退出，**不放回**。

运行进程整个以副本为项目根，上报的脚本 / 输入 / 产物本来就是相对路径，不用另做映射；少数绝对路径由
`Replica.to_project` 换回原项目。

* **正在用的副本谁也不改**：已打开的图在编辑、延迟读取、导出时还会读它。
* **够不着就不用副本**：超过体量上限、磁盘不足、有链接或读不了的文件、复制途中源文件变了——`create` 抛 `ReplicaUnavailable`，
  调用方按今天的安全运行走。宁可不用，也不给脚本一份缺东西的项目。
* 副本里是用户的数据：只在 `data_dir()` 下，不进诊断包。

纯标准库（Flask 父进程的 import 链）。
"""

from __future__ import annotations

import os
import shutil
import stat
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import config, execspec, longpath, procalive, projectcopy

ENV_SWITCH = "TAVOTTO_PROJECT_COPY"
DIRNAME = "project_replicas"
#: 副本之外至少还要留这么多空间
FREE_MARGIN = 1024**3
COPY_THREADS = 8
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


def _identity(st: os.stat_result) -> tuple[int, int]:
    return (st.st_size, st.st_mtime_ns)


def _is_env_dir(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "pyvenv.cfg"))


def _is_link(entry: os.DirEntry) -> bool:
    # Windows 的目录联接不算 symlink，但同样会把读写带到项目外
    return entry.is_symlink() or (hasattr(entry, "is_junction") and entry.is_junction())


def scan(root: str) -> tuple[list[str], dict[str, tuple[int, int]]]:
    """`(目录, {文件: (大小, 修改时间)})`，都相对 `root`。有链接、读不了、超上限就抛。"""
    dirs: list[str] = []
    files: dict[str, tuple[int, int]] = {}
    total = 0
    stack = [""]
    while stack:
        rel_dir = stack.pop()
        try:
            with os.scandir(os.path.join(root, rel_dir) if rel_dir else root) as it:
                for entry in it:
                    rel = os.path.join(rel_dir, entry.name)
                    if _is_link(entry):
                        if entry.name in SKIP_DIRS:
                            continue
                        raise ReplicaUnavailable(REASON_LINK)
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name in SKIP_DIRS or _is_env_dir(entry.path):
                            continue
                        dirs.append(rel)
                        stack.append(rel)
                        continue
                    if entry.name in SKIP_FILES:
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
    #: 复制完那一刻的 `{相对路径: (大小, 修改时间)}`；第三期放回时的基线
    baseline: dict[str, tuple[int, int]] = field(repr=False)
    #: 建它时的副本总目录。删除前拿它核对，不现算：数据目录中途换了也只删自己建的那份
    home: Path = field(repr=False)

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

    def discard(self) -> None:
        """删掉这一份。只在运行进程确认退出后调用；删不掉就抛，由调用方留待下次 `sweep`。"""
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


def create(project: str | os.PathLike) -> Replica:
    """给一次运行建一份完整、独立的副本。建不成抛 `ReplicaUnavailable`，不留残缺目录。"""
    src = Path(os.path.realpath(project))
    base = base_dir()
    if base.is_relative_to(src):
        raise ReplicaUnavailable(REASON_FAILED)  # 数据目录在项目里：会把副本复制进副本
    _sweep_once()
    dirs, files = scan(longpath.long(src))
    holder = base / f"{os.getpid()}-{uuid.uuid4().hex[:12]}"
    # 末级沿用项目文件夹的名字：脚本常拿它当标题或输出名
    root = holder / (src.name or "project")
    try:
        root.mkdir(parents=True, mode=0o700)
        if shutil.disk_usage(root).free < sum(s for s, _ in files.values()) + FREE_MARGIN:
            raise ReplicaUnavailable(REASON_NO_SPACE)
        for rel in dirs:
            os.makedirs(longpath.long(root / rel), exist_ok=True)

        def copy(rel: str) -> None:
            target = longpath.long(root / rel)
            shutil.copy2(longpath.long(src / rel), target, follow_symlinks=False)
            # 只读的原件拷过来也只读；脚本要能改写自己的副本
            os.chmod(target, os.stat(target).st_mode | stat.S_IWUSR)

        with ThreadPoolExecutor(COPY_THREADS) as threads:
            list(threads.map(copy, files))
        if scan(longpath.long(src)) != (dirs, files):
            raise ReplicaUnavailable(REASON_CHANGED)
    except ReplicaUnavailable:
        shutil.rmtree(longpath.long(holder), ignore_errors=True)
        raise
    except OSError as exc:
        shutil.rmtree(longpath.long(holder), ignore_errors=True)
        raise ReplicaUnavailable(REASON_FAILED) from exc
    return Replica(project=src, root=root, baseline=files, home=holder.parent)
