"""脚本运行用的项目副本（ADR 0255 第一、二期）：每次运行一份、独占到运行进程退出，结果由 `replicaputback` 放回；退出后留作下次增量同步的底子。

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
import json
import logging
import os
import shutil
import stat
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import (
    atomicio,
    config,
    execspec,
    figcapture,
    longpath,
    procalive,
    projectcopy,
    winchangetime,
    writejournal,
)

LOG = logging.getLogger("tavotto.engine")
ENV_SWITCH = "TAVOTTO_PROJECT_COPY"
DIRNAME = "project_replicas"
#: 副本之外至少还要留这么多空间
FREE_MARGIN = 1024**3
COPY_THREADS = 8
#: 不超过这么大的文件先整份读完、放手，再写副本；`COPY_THREADS` 个线程合计至多占这么多倍的内存
READ_WHOLE = 8 << 20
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
CHILD_FILE = "child.pid"
#: 起进程之前先写上它：之后没换成真的进程号，就是不知道有没有人在用
CHILD_UNKNOWN = "?"
#: 不知道有没有人在用的，最多等这么久
CHILD_UNKNOWN_S = 7 * 24 * 3600
#: 结果没能放回项目的副本至多留几份（一般只剩没放成的那几个文件），再多就删最早的
KEEP_UNSAVED = 5

REASON_TOO_LARGE = "too_large"
REASON_NO_SPACE = "no_space"
REASON_LINK = "link"
REASON_UNREADABLE = "unreadable"
REASON_CHANGED = "changed_during_copy"
REASON_FAILED = "copy_failed"


def enabled() -> bool:
    """默认开；`TAVOTTO_PROJECT_COPY=0` 整个关掉，退回直接在项目上跑的安全运行。"""
    return os.environ.get(ENV_SWITCH, "").strip().lower() not in ("0", "false", "no", "off")


class ReplicaUnavailable(Exception):
    """这次不用副本。`reason` 是闭集，不含路径。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


#: (大小, 修改时间, 更改时间, inode)。前两项是内容的判据，后两项只用来认出「动过又拨回去」。
#: 更改时间在 Windows 上取自 `winchangetime`（那里的 ctime 是创建时间）；取负数 = 备副本时刚动过的（`_look`）
Identity = tuple[int, int, int, int]


#: 指认的数据拷到一半时的暂存
INCOMING_FILE = "incoming"


def _identity(st: os.stat_result, changed: int | None = None) -> Identity:
    return (st.st_size, st.st_mtime_ns, changed or st.st_ctime_ns, st.st_ino)


def _is_env_dir(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "pyvenv.cfg"))


def _leads_elsewhere(st: os.stat_result) -> bool:
    """链接，或 Windows 的目录联接（不算 symlink，但同样会把读写带到项目外）。

    联接按重解析标记认：`is_junction` 3.12 才有。不能一见重解析点就算——OneDrive 里的普通文件也是。"""
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == _JUNCTION


#: `stat.IO_REPARSE_TAG_MOUNT_POINT`，别的系统上没有这个常量
_JUNCTION = 0xA0000003


def _is_link(entry: os.DirEntry) -> bool:
    return _leads_elsewhere(entry.stat(follow_symlinks=False))


def is_plain_dir(path: Path) -> bool:
    """真文件夹：不是链接，也不是目录联接。"""
    try:
        st = os.lstat(longpath.long(path))
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not _leads_elsewhere(st)


def check_owned(replica: Replica) -> None:
    """动手删改之前：真是我们建的那一份，而且根和它上面直到这次运行的目录，没有一级被脚本换成链接。"""
    holder, path = replica.holder, replica.root
    if holder.parent != replica.home:
        raise ValueError("Not a project replica")
    while path != replica.home:
        if not is_plain_dir(path):
            raise ReplicaUnavailable(REASON_LINK)
        path = path.parent


def root_name(project: Path) -> str:
    """副本文件夹的名字，沿用项目的：脚本常拿它当标题或输出名。"""
    return "project" if project.name in ("", figcapture.COPY_NEST) else project.name


def uppers(project: Path) -> list[Path]:
    """项目的各级上级，从近到远；项目就是一个盘的根时，再往上还是它自己。"""
    return list(project.parents) or [project]


def scan(root: str, *, everything: bool = False) -> tuple[list[str], dict[str, Identity]]:
    """`(目录, {文件: 身份})`，都相对 `root`。有链接、读不了、超上限就抛。`everything` 用来看副本自己：什么都不跳过。"""
    dirs: list[str] = []
    files: dict[str, Identity] = {}
    total = 0
    stack = [""]
    while stack:
        rel_dir = stack.pop()
        here = os.path.join(root, rel_dir) if rel_dir else root
        changed = winchangetime.of_directory(here)
        try:
            with os.scandir(here) as it:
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
                    files[rel] = _identity(st, changed.get(entry.name))
                    total += st.st_size
                    if len(files) > projectcopy.MAX_FILES or total > projectcopy.MAX_BYTES:
                        raise ReplicaUnavailable(REASON_TOO_LARGE)
        except OSError as exc:
            raise ReplicaUnavailable(REASON_UNREADABLE) from exc
    return dirs, files


#: `ExecutionSpec` 的每个字段在副本里跑时怎么办。新增字段必须在这里登记，否则看护用例变红：
#: move = 换到副本（`Replica.execution_spec`）；keep = 带路径但必须留原样；plain = 不带路径
SPEC_FIELDS = {
    "project_root": "move",
    "cwd": "move",
    "cwd_mode": "move",
    "raw_target": "move",
    "script_source": "move",
    "argv": "move",
    "input_remap": "move",
    "ignored_paths": "move",
    "interpreter": "keep",  # 项目里的虚拟环境不进副本，用原来那一份
    "sandbox": "keep",  # 会话目录，在项目之外
    "write_roots": "keep",  # 授权给原项目的目录；副本由运行进程另外放行
    "env": "keep",  # 只有内置解释器的增量；用户设的环境变量走 `run_env`
    "profile": "plain",
    "target_kind": "plain",
    "target": "plain",  # 项目相对路径
    "entry": "plain",
    "passthrough_savefig": "plain",
    "run_config": "plain",
    "owner": "plain",
    "env_source": "plain",
    "stdin": "plain",
    "stem_aliases": "plain",
    "module_name": "plain",
}


@dataclass
class Replica:
    project: Path
    root: Path
    #: 同步完那一刻的 `{相对路径: (源身份, 副本身份)}`：下次增量同步的对账表，也是第三期放回时的基线
    #: 源身份为 None = 项目里没有，是 `provide` 替用户放进来的
    synced: dict[str, tuple[Identity | None, Identity]] = field(repr=False)
    #: 建它时的副本总目录。删除前拿它核对，不现算：数据目录中途换了也只删自己建的那份
    home: Path = field(repr=False)
    #: 同步完那一刻的目录（相对路径）
    dirs: frozenset[str] = field(repr=False)
    #: 已交还或已删。一份只能交还一次：再交一次时它可能已经借给别的运行了
    done: bool = field(default=False, init=False, repr=False)
    #: 与用户的改动冲突、已另存过的 `{相对路径: 副本身份}`：没再变就不重复处理
    aside: dict[str, Identity] = field(default_factory=dict, init=False, repr=False)
    #: 想放回而没放成的 `{相对路径: 放回时的基线}`。还有它们时副本不许删、不许拿去给别的运行用
    unsaved: dict[str, Identity | None] = field(default_factory=dict, init=False, repr=False)
    #: 它们没放成那一刻在副本里的身份：之后又变了，就不再是跑完时的那份
    unsaved_as: dict[str, Identity] = field(default_factory=dict, init=False, repr=False)
    #: 这次运行里算脚本源码的后缀：项目里已有的，不拿副本里的去改（正在编辑它的是用户）
    sources: tuple[str, ...] = field(default=(".py",), init=False, repr=False)
    #: 看不清的那几处（空串 = 整个都没看成），说不准里面还有没有没放回的：同样不许删
    unread: list[str] = field(default_factory=list, init=False, repr=False)

    @property
    def holder(self) -> Path:
        """这次运行自己的目录：副本、记账、脚本写到项目外面的结果都在里面。"""
        return Path(figcapture.copy_holder(self.root))

    @property
    def unsure(self) -> bool:
        return bool(self.unread)

    def to_project(self, text: str) -> str:
        """把一段文字里的副本路径换回原项目路径（两种斜杠都认；Windows 报错里写成双反斜杠的也认）。"""
        if self.token not in text:
            return text
        # 副本上面垫的那几层也换回真实的上级，由长到短
        above = uppers(self.project)
        for here, there in (
            (self.root, self.project),
            *zip(self.root.parents, [*above, above[-1]]),
        ):
            if here == self.home:
                break
            for sep in {os.sep, "/", repr(os.sep)[1:-1]}:
                old, new = (str(p).replace(os.sep, sep) for p in (here, there))
                if new.endswith(sep):  # 盘的根自带一个斜杠
                    text = text.replace(old + sep, new)
                text = text.replace(old, new)
        return text

    def map_back(self, value):
        """把一份 JSON 值里的副本路径换回原项目（键不动：协议的键不是路径）。"""
        if isinstance(value, str):
            return self.to_project(value)
        if isinstance(value, list):
            return [self.map_back(v) for v in value]
        if isinstance(value, dict):
            return {k: self.map_back(v) for k, v in value.items()}
        return value

    def enter(self, path: str, *, must_exist: bool = True) -> str:
        """项目里的绝对路径换成副本里的那一份；相对的、项目外的、副本里没有的原样。"""
        if not os.path.isabs(path):
            return path
        try:
            rel = os.path.relpath(os.path.realpath(path), os.path.realpath(self.project))
        except ValueError:  # Windows 上不同盘
            return path
        if rel == os.pardir or rel.startswith(os.pardir + os.sep):
            return path
        copied = os.path.normpath(os.path.join(self.root, rel))
        return copied if not must_exist or os.path.exists(copied) else path

    def enter_token(self, text: str) -> str:
        """命令行参数：整个是绝对路径，或 `--out=/项目/结果` 这种。要写的文件可以还不存在。"""
        head, eq, tail = text.partition("=")
        if eq and head.startswith("-"):
            return head + eq + self.enter(tail, must_exist=False)
        return self.enter(text, must_exist=False)

    def enter_rules(self, rules) -> list[dict]:
        """改指表：目标换到副本；写死项目绝对路径的 `from` 另加一条副本写法（脚本拿 `__file__` 拼出来的是它）。"""
        moved = [{**rule, "to": self.enter(rule["to"])} for rule in rules]
        for rule in list(moved):
            source = self.enter(rule["from"], must_exist=False)
            if source != rule["from"] and len(moved) < figcapture.MAX_REMAP_RULES:
                moved.append({**rule, "from": source})
        return moved

    def input_declaration(self, candidate: dict) -> dict:
        """声明过的输入换成副本里的那一份，规则与 `execution_spec` 给运行进程的同一份。`scope` 是批准时的身份，不动。"""

        def rows(items):
            return [{**row, "path": self.enter(row["path"])} for row in items]

        return {
            **candidate,
            "script_path": self.enter(candidate["script_path"]),
            "files": rows(candidate["files"]),
            "prefixes": rows(candidate["prefixes"]),
            "rules": self.enter_rules(candidate["rules"]),
        }

    def run_payload(self, payload: dict) -> dict:
        """安全运行的参数走私有请求，不在规格的命令行里：这里换。"""
        run = payload.get("run")
        if not run:
            return payload
        return {**payload, "run": {**run, "argv": [self.enter_token(a) for a in run["argv"]]}}

    def run_env(self, env: dict, names) -> dict:
        """用户给项目设的环境变量（`names`）里的项目路径换到副本；解释器自己的那些不碰。"""

        def value(text: str) -> str:
            return os.pathsep.join(self.enter(t, must_exist=False) for t in text.split(os.pathsep))

        return {**env, **{k: value(env[k]) for k in names if k in env}}

    @property
    def token(self) -> str:
        """这份副本独有的目录名：先在原文里找它，没有就不必逐项换路径。"""
        return self.holder.name

    def execution_spec(self, spec):
        """`spec` 的执行版（安全运行与用户自己的 Python 共用）。原 `spec` 是身份（回执、监听、授权、缓存键），一字不动。

        规格里指向项目的路径**只在这里换**；每个字段怎么处理登记在 `SPEC_FIELDS`。"""
        root = str(self.root)
        if spec.profile == execspec.PROFILE_NATIVE:
            mode, cwd = spec.cwd_mode, self.enter(spec.cwd)
            # 工作目录在项目外时留原样，相对写法的脚本路径会从那里绕回原项目
            target = (
                self.enter(os.path.join(spec.cwd, spec.raw_target)) if cwd == spec.cwd else None
            )
        else:
            # 会话沙盒档也在副本的脚本目录里跑：副本本身就是隔离，不必再让脚本看见一个空目录
            sandboxed = spec.cwd_mode == execspec.CWD_SANDBOX
            mode = execspec.CWD_PROJECT if sandboxed else spec.cwd_mode
            cwd, target = execspec.run_cwd(root, spec.target, mode) or root, None
        ignored = [self.enter(p, must_exist=False) for p in spec.ignored_paths]
        return replace(
            spec,
            project_root=root,
            cwd=cwd,
            cwd_mode=mode,
            raw_target=target or self.enter(spec.raw_target),
            script_source=self.enter(spec.script_source) if spec.script_source else None,
            argv=tuple(self.enter_token(a) for a in spec.argv),
            input_remap=tuple(self.enter_rules(spec.input_remap)),
            # 两种写法都忽略：脚本可能拿 `__file__` 拼，也可能写死
            ignored_paths=tuple(dict.fromkeys([*spec.ignored_paths, *ignored])),
        )

    def expect_child(self) -> None:
        """马上要起进程：从这一刻起，到记下进程号之前崩掉的，`sweep` 也不当成没人在用。"""
        (self.holder / CHILD_FILE).write_text(CHILD_UNKNOWN, encoding="ascii")

    def note_child(self, pid: int) -> None:
        """记下在里面跑的进程：Tavotto 崩了它可能还在跑，`sweep` 要等它结束。写不下就抛，调用方必须停掉那个进程。"""
        (self.holder / CHILD_FILE).write_text(str(pid), encoding="ascii")

    def provide(self, source: str | os.PathLike, rel: str) -> None:
        """开跑之前把用户指认的数据放到副本的 `rel`，登记成「项目里没有、这里原本就是这样」。放不成就抛。

        登记过的内容没变就不放回项目，下次同步也会清掉；脚本改写了它才算脚本的结果。先在副本外面拷完整再放进去：
        拷到一半的数据脚本照样读得出，会画出少了数据的图。`source` 要是真实文件，不能是链接。"""
        check_owned(self)
        top = os.path.realpath(self.root)
        placed = Path(top, os.path.normpath(rel))
        folder = os.path.realpath(placed.parent)
        if os.path.commonpath([top, folder]) != top or os.path.lexists(longpath.long(placed)):
            raise ReplicaUnavailable(REASON_FAILED)
        before = os.stat(longpath.long(source), follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode):
            raise ReplicaUnavailable(REASON_FAILED)
        if shutil.disk_usage(top).free < before.st_size + FREE_MARGIN:
            raise ReplicaUnavailable(REASON_NO_SPACE)
        whole = self.holder / INCOMING_FILE
        try:
            _copy_file(longpath.long(source), longpath.long(whole))
            after = os.stat(longpath.long(source), follow_symlinks=False)
            size = os.stat(longpath.long(whole)).st_size
            if _identity(after)[:2] != _identity(before)[:2] or size != before.st_size:
                raise ReplicaUnavailable(REASON_CHANGED)
            os.makedirs(longpath.long(folder), exist_ok=True)
            os.rename(longpath.long(whole), longpath.long(placed))
        finally:
            with suppress(OSError):
                whole.unlink(missing_ok=True)
        now = os.stat(longpath.long(placed), follow_symlinks=False)
        landed = Path(folder, placed.name).relative_to(top)
        copied = _identity(now, winchangetime.of_file(longpath.long(placed)))
        self.synced[str(landed)] = (None, copied)
        self.dirs = self.dirs | {str(p) for p in landed.parents if p != Path(".")}

    def is_current(self) -> bool:
        """原项目是否还和备好它时一样。"""
        try:
            _, files = scan(longpath.long(self.project))
        except ReplicaUnavailable:
            return False
        return _content(files) == _baseline(self)

    def discard(self) -> None:
        """删掉这一份。删不掉就抛，由调用方留待下次 `sweep`。"""
        holder = self.holder
        if holder.parent != self.home:
            raise ValueError("Not a project replica")
        shutil.rmtree(longpath.long(holder))


def base_dir() -> Path:
    return Path(os.path.realpath(config.data_dir())) / DIRNAME


_swept = False


def _child_running(holder: Path) -> bool:
    """还有没有进程在里面跑。读不出、没写全的一律当有，过了 `CHILD_UNKNOWN_S` 才不等。"""
    path = holder / CHILD_FILE
    try:
        child = int(path.read_text(encoding="ascii"))
    except FileNotFoundError:
        return False  # 从没起过进程，或进程已确认退出（`release`）
    except (OSError, ValueError):
        try:
            return time.time() - path.stat().st_mtime < CHILD_UNKNOWN_S
        except OSError:
            return True
    return procalive.pid_alive(child) is not False


def started(holder: Path) -> int:
    """里面那次运行是什么时候开始的；说不清回 0。"""
    try:
        info = json.loads((holder / writejournal.RUN_FILE).read_text(encoding="utf-8"))
        return int(info["started"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def erase(holder: Path) -> bool:
    """删掉不再需要的一份。先删说明：只删掉一半时，下次不会又从剩下的里面放回东西。"""
    try:
        with suppress(FileNotFoundError):
            (holder / writejournal.RUN_FILE).unlink()
        shutil.rmtree(longpath.long(holder))
        return True
    except OSError:
        return False  # 还被占着：下次启动再来


def limit_unsaved(holders) -> list[Path]:
    """没放成的副本只留最近的 `KEEP_UNSAVED` 份，回删掉了哪些。"""
    olds = sorted(holders, key=started, reverse=True)[KEEP_UNSAVED:]
    if olds:
        LOG.warning("没能放回项目的结果留得太多，删掉最早的 %d 份", len(olds))
    return [old for old in olds if erase(old)]


def _clear(holder: Path, recover) -> bool | None:
    """先救结果再删。没有确认全部保住的不删，回 None：下次启动再试。"""
    if recover is not None:
        try:
            report = recover(holder)
        except Exception as exc:  # noqa: BLE001 — 恢复失败不挡这次运行
            LOG.warning("上次没放完的结果没有恢复，先留着: %s", type(exc).__name__)
            return None
        if report is not None and report.keep:
            LOG.warning("上次没放完的结果还有没放成的，先留着")
            return None
    return erase(holder)


def sweep(recover=None, running: list[Path] | None = None, kept: list[Path] | None = None) -> int:
    """删掉属主进程已不在的副本（上次崩溃或被强杀留下的），回删了几份。量不清属主死活的一律留着。

    `recover(holder)` 在删之前叫一次：把里面还没放回的结果救回来（`replicaputback.recover`）。没有全部保住的留着，
    至多 `KEEP_UNSAVED` 份。新的先来：同一个结果有好几份时放最近的那份。

    脚本还在里面跑的先不动，记进 `running`；没有全部保住的记进 `kept`。"""
    removed, kept = 0, [] if kept is None else kept
    try:
        names = [e.name for e in os.scandir(longpath.long(base_dir())) if not _is_link(e)]
    except OSError:
        return 0
    for holder in sorted((base_dir() / name for name in names), key=started, reverse=True):
        pid = holder.name.partition("-")[0]
        if not pid.isdigit() or procalive.pid_alive(int(pid)) is not False:
            continue
        if _child_running(holder):
            if running is not None:
                running.append(holder)
            continue
        cleared = _clear(holder, recover)
        removed += cleared is True
        if cleared is None:
            kept.append(holder)
    limit_unsaved(kept)
    return removed


#: 多久看一次上次崩溃后还在跑的脚本结束了没有
ORPHAN_POLL_S = 5.0


def _clear_when_done(holders: list[Path], recover, kept: list[Path]) -> None:
    """上次崩溃时脚本还在写：等它结束就把结果找回来，不必等到下次启动。没保住的照样留着，并进同一个上限。"""
    while holders:
        time.sleep(ORPHAN_POLL_S)
        for holder in [h for h in holders if not _child_running(h)]:
            holders.remove(holder)
            if _clear(holder, recover) is None:
                kept.append(holder)
                limit_unsaved(kept)


def _sweep_once(recover) -> None:
    global _swept
    if not _swept:
        _swept = True
        running: list[Path] = []
        kept: list[Path] = []
        sweep(recover, running, kept)
        if running:
            threading.Thread(
                target=_clear_when_done,
                args=(running, recover, kept),
                daemon=True,
                name="tavotto-replica-orphans",
            ).start()


def copy_users_file(src: str, dst: str) -> None:
    # Tavotto 自己这时要替换它（刷新登记、导出），就等读完再换
    with atomicio.reading(src):
        _copy_shared(src, dst)


def _copy_shared(src: str, dst: str) -> None:
    """复制用户的文件，连同时间与属性；复制期间尽量不妨碍用户保存它。

    直接改写随时可以。Windows 上「写好临时文件再换上去」只要有人开着原文件就会被拒，所以小文件一次读完就关。"""
    shared = winchangetime.open_shared(src)
    if shared is None:
        shutil.copy2(src, dst, follow_symlinks=False)
        return
    with shared:
        head = shared.read(READ_WHOLE + 1)
        if len(head) > READ_WHOLE:
            with open(dst, "wb") as out:
                out.write(head)
                shutil.copyfileobj(shared, out, 1 << 20)
            head = None
    if head is not None:
        with open(dst, "wb") as out:
            out.write(head)
    shutil.copystat(src, dst)


def _copy_file(src: str, dst: str) -> None:
    if _CLONE is None or _CLONE(os.fsencode(src), os.fsencode(dst), _CLONE_NOFOLLOW) != 0:
        copy_users_file(src, dst)  # 跨卷、文件系统不支持：照常复制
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


def _baseline(replica: Replica) -> dict[str, tuple[int, int]]:
    return {rel: pair[0][:2] for rel, pair in replica.synced.items() if pair[0] is not None}


def _remove_file(path: str) -> None:
    try:
        os.unlink(path)
    except PermissionError:
        os.chmod(path, stat.S_IWUSR)  # Windows 上只读文件删不掉
        os.unlink(path)


def _look(src: Path) -> tuple[list[str], dict[str, Identity]]:
    """看一遍原项目。刚动过的文件把更改时间取负：下次同步必不相等、一定重拷，真实的值还在，放回时照样核得出用户改没改。"""
    since = time.time_ns() - FRESH_NS
    dirs, files = scan(longpath.long(src))
    return dirs, {
        rel: (ident[0], ident[1], -ident[2], ident[3])
        if max(ident[1], ident[2]) >= since
        else ident
        for rel, ident in files.items()
    }


def _sync(src: Path, root: Path, source, known: dict[str, tuple[Identity, Identity]]):
    """让 `root` 与 `src` 逐文件一致，回新的对账表。

    `known` 是上次同步完的 `{相对路径: (源身份, 副本身份)}`：两边都没动过的才留着不拷。副本里被上一个脚本改过、删过、
    多出来的，因此都会复原——身份含更改时间，改完再把修改时间拨回去也认得出。"""
    dirs, files = source
    have_dirs, have = scan(longpath.long(root), everything=True) if known else ([], {})
    keep = {
        rel
        for rel, ident in files.items()
        if rel in have and ident[2] > 0 and known.get(rel) == (ident, have[rel])
    }
    todo = [rel for rel in files if rel not in keep]
    need = sum(files[rel][0] for rel in todo)
    freed = sum(ident[0] for rel, ident in have.items() if rel not in keep)
    # 先看装不装得下再动手删：`restore` 恢复不成时，脚本已经写出来的还在
    if shutil.disk_usage(root).free + freed < need + FREE_MARGIN:
        raise ReplicaUnavailable(REASON_NO_SPACE)
    for rel in have:
        if rel not in keep:
            _remove_file(longpath.long(root / rel))
    wanted = set(dirs)
    for rel in sorted(have_dirs, key=len, reverse=True):
        if rel not in wanted:
            os.rmdir(longpath.long(root / rel))
    for rel in dirs:
        os.makedirs(longpath.long(root / rel), exist_ok=True)
    ahead = getattr(_local, "ahead", False)

    def copy(rel: str) -> None:
        if ahead and src in _closed:
            raise ReplicaUnavailable(REASON_FAILED)  # 只是提前备的，项目已经关了：别再碰用户的文件
        _copy_file(longpath.long(src / rel), longpath.long(root / rel))

    with ThreadPoolExecutor(COPY_THREADS) as threads:
        list(threads.map(copy, todo))
    now_dirs, now = scan(longpath.long(src))
    if set(now_dirs) != wanted or _content(now) != _content(files):
        raise ReplicaUnavailable(REASON_CHANGED)
    # 留着的刚核对过，只补看新拷的；少扫一遍整份副本
    changed = {
        top: winchangetime.of_directory(longpath.extended(root / top))
        for top in {os.path.dirname(rel) for rel in todo}
    }
    return {
        rel: (
            ident,
            have[rel]
            if rel in keep
            else _identity(
                os.stat(longpath.long(root / rel), follow_symlinks=False),
                changed[os.path.dirname(rel)].get(os.path.basename(rel)),
            ),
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


#: 已关掉的项目：还在后台备的、还在收尾的运行，备完 / 交还时直接删，不留作空闲
_closed: set[Path] = set()


def drop_idle(project: str | os.PathLike | None = None, *, wait: bool = False) -> None:
    """删掉空闲副本；给了项目 = 它关掉了，只删它的，之后交还的也不留，直到再打开（`prepare`）。

    `wait`：等后台正在备的那份停手。调用方接着要改名或删掉项目文件夹时用，Windows 上有人开着里面的文件就动不了。"""
    src = None if project is None else Path(os.path.realpath(project))
    with _idle_lock:
        if src is not None:
            _closed.add(src)
        olds = [r for r in _idle if src is None or r.project == src]
        _idle[:] = [r for r in _idle if r not in olds]
        ready = _preparing.get(src) if wait and src is not None else None
    _drop(olds)
    if ready is not None:
        ready.wait(STOP_WAIT_S)


#: 正在后台备的那份收到停手后至多等它这么久：手上最后几个大文件还要拷完
STOP_WAIT_S = 10.0
#: 正在后台备的 `{项目: 备完的信号}`
_preparing: dict[Path, threading.Event] = {}


def prepare(project: str | os.PathLike, *, recover=None) -> threading.Thread | None:
    """打开项目时在后台先备一份，第一次运行就不用等复制。已有空闲的、正在备的不重复备。绝不抛。"""
    src = Path(os.path.realpath(project))
    with _idle_lock:
        _closed.discard(src)
        if not wanted():
            return None
        if src in _preparing or any(r.project == src for r in _idle):
            return None
        ready = _preparing[src] = threading.Event()

    def work() -> None:
        _local.ahead = True
        try:
            release(_create(src, recover))
        except ReplicaUnavailable as exc:
            LOG.info("没有提前备好项目副本: %s", exc.reason)
        except Exception as exc:  # noqa: BLE001 — 后台准备失败只是没提前，运行时照常再备
            LOG.warning("没有提前备好项目副本: %s", type(exc).__name__)
        finally:
            with _idle_lock:
                _preparing.pop(src, None)
            ready.set()

    thread = threading.Thread(target=work, daemon=True, name="tavotto-project-copy")
    thread.start()
    return thread


def release(replica: Replica) -> None:
    """运行进程**确认退出**后交还：留作下次增量同步的底子，超出 `MAX_IDLE` 份的删掉。

    还有结果没放回的不交还也不删：留在原处，下次启动由 `sweep` 再放一次。"""
    with _idle_lock:
        if replica.done:
            return
        replica.done = True
        with suppress(OSError):
            (replica.holder / CHILD_FILE).unlink()  # 进程号以后会被别的程序用到
        if replica.unsaved or replica.unsure:
            return
        if replica.project in _closed:
            olds = [replica]
        else:
            _idle.append(replica)
            olds = _idle[:-MAX_IDLE]
            del _idle[:-MAX_IDLE]
    _drop(olds)


def _with_baseline(replica: Replica) -> Replica:
    """写下备好这一刻原项目每个文件的样子：运行进程据此认出后来变过的（`figcapture._CopiedProject`）。

    写不成就全当变过，读原文件；但上一次运行留下的那份必须先删掉，删不掉就抛——拿旧登记去比会读错数据。"""
    path = replica.holder / figcapture.COPY_BASELINE_FILE
    path.unlink(missing_ok=True)
    # 上次重跑没用掉的标记也不能留：下一次运行会一上来就不报存图的错
    (path.parent / figcapture.COPY_RESTORED_FILE).unlink(missing_ok=True)
    try:
        path.write_text(json.dumps(_baseline(replica)), encoding="utf-8")
    except OSError:
        pass
    return replica


def restore(replica: Replica) -> Replica:
    """把用过的副本就地恢复成此刻原项目的样子，供同一个运行进程重跑一次。恢复不成就抛，那份副本不能再用。"""
    check_owned(replica)
    src, root = replica.project, replica.root
    source = _look(src)
    synced = _sync(src, root, source, replica.synced)
    fresh = _with_baseline(replace(replica, synced=synced, dirs=frozenset(source[0])))
    (replica.holder / figcapture.COPY_RESTORED_FILE).touch()
    return fresh


def create(project: str | os.PathLike, *, recover=None) -> Replica:
    """给一次运行备一份完整、独占的副本；有同一项目的空闲副本就只补差异。备不成抛 `ReplicaUnavailable`，不留残缺目录。"""
    src = Path(os.path.realpath(project))
    with _idle_lock:
        ready = _preparing.get(src)
    if ready is not None:
        ready.wait()  # 它先开始的，等它总比另起一份抢磁盘快
    return _create(src, recover)


def _create(src: Path, recover) -> Replica:
    base = base_dir()
    if base.is_relative_to(src):
        raise ReplicaUnavailable(REASON_FAILED)  # 数据目录在项目里：会把副本复制进副本
    _sweep_once(recover)
    source = _look(src)
    old = _take_idle(src, base)
    if old is not None:
        try:
            check_owned(old)
            synced = _sync(src, old.root, source, old.synced)
            return _with_baseline(replace(old, synced=synced, dirs=frozenset(source[0])))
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
    root = holder.joinpath(*[figcapture.COPY_NEST] * len(uppers(src)), root_name(src))
    try:
        root.mkdir(parents=True, mode=0o700)
        synced = _sync(src, root, source, {})
    except ReplicaUnavailable:
        shutil.rmtree(longpath.long(holder), ignore_errors=True)
        raise
    except OSError as exc:
        shutil.rmtree(longpath.long(holder), ignore_errors=True)
        raise ReplicaUnavailable(REASON_FAILED) from exc
    return _with_baseline(
        Replica(project=src, root=root, synced=synced, home=base, dirs=frozenset(source[0]))
    )


_local = threading.local()


@contextmanager
def paused(on: bool = True):
    """本线程这一段里不用副本。"""
    outer = getattr(_local, "paused", False)
    _local.paused = outer or on
    try:
        yield
    finally:
        _local.paused = outer


def wanted() -> bool:
    return enabled() and not getattr(_local, "paused", False)
