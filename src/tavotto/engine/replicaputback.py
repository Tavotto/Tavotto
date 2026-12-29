"""脚本跑完后，把副本里的结果放回原项目（ADR 0255 第三期）。

三方比较：基线 = 备副本那一刻（`Replica.synced`）；副本相对基线变了的才看，原项目相对基线也变了就是冲突。

* **用户的改动从不覆盖**：冲突时用户那份不动，脚本那份另存为旁边的 `<名字>_script<后缀>`。
* 改写已有文件之前先留一份备份（`script_backups/`，每个项目至多 `KEEP_BACKUPS` 次）；新文件用排他创建。
* 没跑完的运行只放回新文件：算了几小时的结果不丢，半截的改写不覆盖原件。
* 新名旧名在盘上是同一个文件时（只改大小写、只换 Unicode 写法），是改名，不是「删一个、建一个」。
* 看不清的（列不出的文件夹、换成了链接的）一律不当成删除。
* 覆盖、删除、改名之前的最后一步都重核一次目标，重试也一样。
* 没放成的结果留在副本里，下次启动再放（`keep_unsaved` / `recover`）；后来的运行放成了同一个文件，就不再留旧的。
* 中断后不续写旧清单，重新比较一遍——每一步都可以重做。

纯标准库。
"""

from __future__ import annotations

import calendar
import errno
import filecmp
import json
import logging
import os
import shutil
import stat
import threading
import time
import unicodedata
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from . import (
    atomicio,
    config,
    figcapture,
    longpath,
    projectreplica,
    winchangetime,
    writejournal,
)
from .projectreplica import (
    CHILD_FILE,
    INCOMING_FILE,
    SKIP_DIRS,
    SKIP_FILES,
    Identity,
    Replica,
    ReplicaUnavailable,
    _identity,
    _is_link,
    _remove_file,
    check_owned,
    erase,
    limit_unsaved,
)

LOG = logging.getLogger("tavotto.engine")
BACKUP_DIRNAME = "script_backups"
KEEP_BACKUPS = 10
#: 动手前写下要放回哪些、各自的基线；放完写 `SETTLED_FILE`。只有前者 = 上次放到一半
PENDING_FILE = "putback.json"
#: 在 = 没有「跑完了却没写下清单」的结果。开始放一次跑完的运行时先删掉它：删除在盘满时也做得到，
#: 所以清单没写成也认得出来，恢复时从宽处理
NOTHING_DUE_FILE = "nothing-due"
#: 清单丢了，不知道原件当时什么样：绝不盖，另存在旁边
UNKNOWN_BASE: Identity = (-2, -2, -2, -2)


@dataclass
class Report:
    """都是项目相对路径（`/` 分隔）。"""

    written: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    #: `(用户那份, 脚本那份另存成)`
    kept_aside: list[tuple[str, str]] = field(default_factory=list)
    #: 目标被占用或只读，没写进去
    locked: list[str] = field(default_factory=list)
    #: 别的原因没放成（盘满、换成了链接……）
    failed: list[str] = field(default_factory=list)
    #: 已经有着落的：放了、另存了、本来就一样。副本里的写法。该放的不在这里就是没放成（`_outstanding`）
    done: list[str] = field(default_factory=list, compare=False, repr=False)
    #: `recover` 用：还有没保住的，那份副本不许删
    keep: bool = field(default=False, compare=False)


@dataclass
class _Unsaved:
    """一份还有结果没放回的副本。"""

    project: Path
    root: Path
    started: int
    #: `{相对路径: 放回时的基线}`，与 `Replica.unsaved` 是同一个
    files: dict[str, Identity | None]
    #: 看不清的那几处（空串 = 整个都没看成）：有它们就整份留着，不清理
    unread: list[str] = field(default_factory=list)
    #: 运行进程已经退出，没有别人在用它了
    released: bool = False

    @property
    def whole(self) -> bool:
        return bool(self.unread)


_locks_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}
#: 我们自己放进项目的文件此刻的身份：两次运行先后写同一个文件，不能把上一次的结果当成用户的修改
_ours: dict[str, Identity] = {}
#: `{副本目录: 里面没放回的}`，本进程见过的
_kept: dict[Path, _Unsaved] = {}
#: 没放成、当时又没有回包可带的 `{项目: [相对路径]}`：下一次出图时说
_late: dict[Path, list[str]] = {}


def tell_later(project: Path, names) -> None:
    if names:
        with _locks_guard:
            _late[project] = list(dict.fromkeys([*_late.get(project, ()), *names]))


def take_late(project: Path) -> list[str]:
    with _locks_guard:
        return _late.pop(project, [])


def _project_lock(project: Path) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(os.path.normcase(str(project)), threading.Lock())


def forget(replica: Replica) -> None:
    """这次运行的结果绝不放回：上一次留下的说明与清单先删掉，删不掉就抛。完成标记留着。"""
    for name in (writejournal.RUN_FILE, writejournal.JOURNAL_FILE, PENDING_FILE):
        (replica.holder / name).unlink(missing_ok=True)


def start(replica: Replica, *, relative_lands: bool, native: bool, allowed=None) -> None:
    """一次运行开始前写下说明；没有它，运行进程不记账、事后也不放回。`allowed` 同 `put_back`：崩溃后恢复要守同一个范围。"""
    holder = replica.holder
    _kept.pop(holder, None)
    for name in (writejournal.JOURNAL_FILE, writejournal.SETTLED_FILE, PENDING_FILE):
        (holder / name).unlink(missing_ok=True)
    (holder / NOTHING_DUE_FILE).touch()
    _write_json(
        holder / writejournal.RUN_FILE,
        {
            "project": str(replica.project),
            "started": time.time_ns(),
            "relative_lands": relative_lands,
            "native": native,
            "nest": _nest(replica),
            # 崩溃后靠它分出哪些是脚本新写的
            "known": sorted(replica.synced),
            "sources": replica.sources,
            "provided": {r: pair[1][:2] for r, pair in replica.synced.items() if pair[0] is None},
            "allowed": None if allowed is None else [os.path.realpath(a) for a in allowed],
        },
    )


def run_again(replica: Replica) -> None:
    """同一份副本里又要跑一遍脚本：上一遍的完成标记不再算数，它放过的不算这一遍新写的。"""
    holder = replica.holder
    if not (holder / writejournal.SETTLED_FILE).exists():
        return
    info = _run_info(holder)
    if info is not None:
        _note_known(replica, info)
        (holder / NOTHING_DUE_FILE).touch()
        (holder / writejournal.SETTLED_FILE).unlink()


def _write_json(path: Path, value) -> None:
    """要么是整份新的，要么还是旧的：写到一半崩掉不能让恢复读到半截。"""
    atomicio.write_bytes(path, json.dumps(value).encode("utf-8"))


def _run_info(holder: Path) -> dict | None:
    """这次运行的说明；没有就 None。有却读不了要抛：不能当成「没什么要放回」。"""
    try:
        text = (holder / writejournal.RUN_FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    info = json.loads(text)
    if not isinstance(info, dict) or not info.get("project"):
        raise ValueError("Unreadable run description")
    return info


def _pending(holder: Path) -> dict | None:
    """放回清单；没写成就 None，读不了要抛。"""
    try:
        return json.loads((holder / PENDING_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _under(rel: str, top: str) -> bool:
    return rel == top or rel.startswith(top + os.sep)


def _lands(holder: Path, known) -> dict[str, bool]:
    """读记账：`{相对路径: 今天会不会落盘}`。改名带着来历走；改名前就在项目里的原件，挪到哪都不放回。"""
    lands: dict[str, bool] = {}
    # 今天被接住（没落盘）的路径，后来的 `open('w')` 也接着进覆盖层
    caught: set[str] = set()
    try:
        text = (holder / writejournal.JOURNAL_FILE).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return lands
    for line in text.splitlines():
        try:
            op, *args = json.loads(line)
        except ValueError:
            continue  # 被强杀时最后一行可能只有半截
        if op == "w":
            rel, value, *off = args
            if any(off):
                caught.add(rel)
            lands[rel] = value and rel not in caught
        elif op == "d":
            for rel in [r for r in lands if _under(r, args[0])]:
                del lands[rel]
            caught = {r for r in caught if not _under(r, args[0])}
        elif op == "r":
            src, dst = args
            if src is None or dst is None:
                continue
            moved = {r: lands.pop(r) for r in list(lands) if _under(r, src)}
            for rel in known:
                if _under(rel, src):
                    moved.setdefault(rel, False)
            carried = {r for r in caught if _under(r, src)}
            caught = {r for r in caught - carried if not _under(r, dst)}
            caught |= {dst + r[len(src) :] for r in carried}
            for rel, value in moved.items():
                lands[dst + rel[len(src) :]] = value
    return lands


def _walk(
    root: Path, *, everything: bool = False
) -> tuple[list[str], dict[str, Identity], dict[str, bool]]:
    """副本此刻的目录、普通文件、看不清的。链接与特殊文件不放回，版本库、环境、缓存也不放回。

    「看不清的」是链接、特殊文件、列不出来的文件夹：在它们底下找不到的，不等于脚本删了。值为真 = 出错没看成，
    里面可能还有结果；为假 = 本来就不放回的那几种。根都列不出来就抛。`everything` = 版本库、环境、缓存也算。"""
    dirs: list[str] = []
    files: dict[str, Identity] = {}
    blind: dict[str, bool] = {}
    stack = [""]
    while stack:
        rel_dir = stack.pop()
        changed = winchangetime.of_directory(longpath.extended(root / rel_dir))
        try:
            with os.scandir(longpath.long(root / rel_dir)) as it:
                entries = list(it)
        except OSError:
            if not rel_dir:
                raise
            blind[rel_dir] = True
            continue
        for entry in entries:
            rel = os.path.join(rel_dir, entry.name)
            try:
                if _is_link(entry):
                    blind[rel] = False
                elif entry.is_dir(follow_symlinks=False):
                    if everything or entry.name not in SKIP_DIRS:
                        dirs.append(rel)
                        stack.append(rel)
                elif everything or entry.name not in SKIP_FILES:
                    st = os.stat(entry.path, follow_symlinks=False)
                    if stat.S_ISREG(st.st_mode):
                        files[rel] = _identity(st, changed.get(entry.name))
                    else:
                        blind[rel] = False
            except OSError:
                blind[rel] = True
    return dirs, files, blind


def _entry(path: Path) -> tuple[int, int] | None:
    try:
        st = os.lstat(longpath.long(path))
    except OSError:
        return None
    return st.st_dev, st.st_ino


def _fold(rel: str) -> str:
    return unicodedata.normalize("NFC", rel).casefold()


def _renamed(project: Path, gone, new) -> dict[str, str]:
    """`{新名: 旧名}`：副本里旧名没了、多了新名，而在项目里它俩是**同一个**目录项。

    盘分不分大小写、认不认 Unicode 的两种写法各不相同，所以问盘，不只比名字；盘不给编号的才比名字。"""
    olds: dict[object, str] = {}
    for rel in gone:
        entry = _entry(project / rel)
        if entry is not None:
            olds[entry if entry[1] else _fold(rel)] = rel
    out = {}
    for rel in new:
        entry = _entry(project / rel) if olds else None
        if entry is not None:
            old = olds.pop(entry if entry[1] else _fold(rel), None)  # 一个旧名只认一个新名
            if old is not None:
                out[rel] = old
    return out


def _blocked_by(project: Path, dst: Path) -> Path | None:
    """`dst` 的上级里，项目中不是文件夹的那一级；没有就 None。"""
    parent = dst.parent
    while parent != project and project in parent.parents:
        if os.path.lexists(longpath.long(parent)):
            return None if os.path.isdir(longpath.long(parent)) else parent
        parent = parent.parent
    return None


def _now(path: Path) -> Identity | None:
    try:
        st = os.stat(longpath.long(path), follow_symlinks=False)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if not stat.S_ISREG(st.st_mode):
        return (-1, -1, -1, -1)
    return _identity(st, winchangetime.of_file(longpath.long(path)))


def _untouched(path: Path, base: Identity | None, ours: bool = True) -> bool:
    """用户没动过：和备副本时一样，或者（`ours`）现在这份就是我们自己刚放进去的。"""
    now = _now(path)
    if ours and now is not None and _ours.get(os.path.normcase(str(path))) == now:
        return True
    if base is None or now is None:
        return base is now
    # 四项都要一样。改权限、网盘打标记也会动更改时间，分不清是不是改了内容：宁可多存一份，不可盖掉用户的
    return now == (base[0], base[1], abs(base[2]), base[3])


def _same(a: Path, b: Path) -> bool:
    try:
        return filecmp.cmp(longpath.long(a), longpath.long(b), shallow=False)
    except OSError:
        return False


def _contained(project: Path, dst: Path) -> bool:
    """目标的上级目录解开链接后还在项目里。"""
    parent = dst.parent
    while not parent.exists():
        parent = parent.parent
    return Path(os.path.realpath(parent)).is_relative_to(os.path.realpath(project))


def _stage(src: Path, dst: Path) -> Path:
    tmp = atomicio._next_tmp(dst)  # noqa: SLF001 — 崩溃后由 `reap_orphan_tmps` 按同一种名字回收
    try:
        shutil.copy2(longpath.long(src), longpath.long(tmp))
        atomicio.fsync_file(tmp)
    except BaseException:
        atomicio._discard(tmp)  # noqa: SLF001
        raise
    return tmp


def _create(src: Path, dst: Path) -> None:
    """新建；已经有了就抛 `FileExistsError`。"""
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
    except FileExistsError as exc:
        # 上级是个普通文件：不是重名，换个文件名再试也没用
        raise NotADirectoryError(str(dst.parent)) from exc
    tmp = _stage(src, dst)
    try:
        atomicio.publish_file_if_absent(tmp, dst)
    finally:
        atomicio._discard(tmp)  # noqa: SLF001


def _aside(src: Path, dst: Path) -> Path:
    """脚本那份另存在旁边；已经另存过一模一样的就用那一份。"""
    n = 1
    while True:
        side = dst.with_name(f"{dst.stem}_script{'' if n == 1 else n}{dst.suffix}")
        if side.exists() and _same(src, side):
            return side
        try:
            _create(src, side)
            return side
        except FileExistsError:
            n += 1


def _aside_folder(blocker: Path) -> Path:
    """用户在那里有个同名的文件：脚本的文件夹另存在旁边。"""
    n = 1
    while True:
        side = blocker.with_name(f"{blocker.name}_script{'' if n == 1 else n}")
        if not os.path.lexists(side) or (side.is_dir() and not side.is_symlink()):
            return side
        n += 1


class _Backups:
    """这次运行的备份目录，用到才建。"""

    def __init__(self, project: Path):
        import hashlib  # noqa: PLC0415

        key = hashlib.sha256(os.path.normcase(str(project)).encode()).hexdigest()[:16]
        self.root = Path(config.data_dir()) / BACKUP_DIRNAME / key
        self.dir: Path | None = None

    def _stamped(self) -> list[tuple[int, Path]]:
        """已有的备份，从旧到新：（名字里的时刻，目录）。名字不是我们起的不算，也就不会被清理。"""
        found = []
        for path in self.root.iterdir() if self.root.is_dir() else ():
            clock, _, nanos = path.name.rpartition("_")
            if len(nanos) != 9 or not nanos.isdecimal() or not path.is_dir():
                continue
            try:
                seconds = calendar.timegm(time.strptime(clock, "%Y%m%d_%H%M%S"))
            except ValueError:
                continue
            found.append((seconds * 10**9 + int(nanos), path))
        return sorted(found)

    def keep(self, project: Path, rel: str) -> None:
        if self.dir is None:
            # 总排在已有的后面：时钟往回拨、换时区，或旧版按本地时间起的名字，都不能让新备份被当成最旧的删掉
            stamp = max([time.time_ns(), *(old + 1 for old, _ in self._stamped())])
            clock = time.strftime("%Y%m%d_%H%M%S", time.gmtime(stamp // 10**9))
            self.dir = self.root / f"{clock}_{stamp % 10**9:09d}"
        dest = self.dir / rel
        os.makedirs(longpath.long(dest.parent), mode=0o700, exist_ok=True)
        projectreplica.copy_users_file(longpath.long(project / rel), longpath.long(dest))
        atomicio.fsync_file(dest)

    def prune(self) -> None:
        if self.dir is None:
            return
        try:
            olds = self._stamped()[:-KEEP_BACKUPS]
        except OSError:
            return
        for _, old in olds:
            shutil.rmtree(longpath.long(old), ignore_errors=True)


#: 这次运行的目录里由我们自己写的
_OURS = frozenset(
    {
        CHILD_FILE,
        INCOMING_FILE,
        PENDING_FILE,
        NOTHING_DUE_FILE,
        writejournal.RUN_FILE,
        writejournal.JOURNAL_FILE,
        writejournal.SETTLED_FILE,
        figcapture.COPY_BASELINE_FILE,
        figcapture.COPY_RESTORED_FILE,
    }
)


@dataclass
class _Stray:
    """脚本写到副本外面的一项：在 `here` 里叫 `name`，本来要写进 `there`；`up` 是给人看的前缀。"""

    here: Path
    name: str
    there: Path
    up: str


def _strays(holder: Path, project: Path, nest: int) -> list[_Stray]:
    """逐级看副本外面多出来的。`nest` = 副本上面垫了几层；旧版没垫，副本直接在 `holder` 里。

    列不出来就抛。那几层里有被换成链接的，不跟过去：底下的够不着，由调用方当没看清处理。"""
    found, uppers = [], projectreplica.uppers(project)
    here = holder
    for level in range(nest, -1, -1):
        inner = figcapture.COPY_NEST if level else projectreplica.root_name(project)
        there, up = uppers[min(level, len(uppers) - 1)], "../" * (level + 1)
        with os.scandir(longpath.long(here)) as it:
            names = sorted(e.name for e in it)
        for name in names:
            ours = here == holder and (name in _OURS or atomicio.tmp_target(name) in _OURS)
            if name != inner and not ours:
                found.append(_Stray(here, name, there, up))
        here = here / inner
        if level and not projectreplica.is_plain_dir(here):
            break
    return found


def _nest(replica: Replica) -> int:
    return len(replica.root.relative_to(replica.holder).parts) - 1


def _by_plain_dirs(top: Path, rel: str) -> bool:
    """从 `top` 到 `rel` 的上级，每一级都是真文件夹：动它之前再看一遍，不能经目录联接碰到别处的文件。"""
    path = (top / rel).parent
    while path != top:
        if not projectreplica.is_plain_dir(path):
            return False
        path = path.parent
    return projectreplica.is_plain_dir(top)


def _bring_out(strays: list[_Stray], project: Path, allowed, report: Report) -> list[str]:
    """脚本写到副本外面的，本来是要写到项目外面的那一级（`Path(__file__).parent.parent / "结果"`）：搬过去。

    那里已有的一律不动，脚本那份另存。没搬成的点名并回它们的名字：有它们在，这份副本不许删。
    只删搬走了的文件和空了的文件夹，不整棵删：说不清的都留着。平常走不到这里：看得出要往外走的脚本不用副本。"""
    if not strays:
        return []
    stuck: list[str] = []
    roots = None if allowed is None else [os.path.realpath(a) for a in allowed]
    # 项目所在的盘不在时一个也不搬：照着路径建文件夹，会建在挂载点上
    away = not project.is_dir()

    def lost(shown: str, exc: OSError | None = None) -> None:
        LOG.warning("写到项目外面的结果没有搬过去: %s", type(exc).__name__ if exc else "kept")
        (report.locked if isinstance(exc, PermissionError) else report.failed).append(shown)
        stuck.append(shown)

    def permitted(folder: Path) -> None:
        real = os.path.realpath(folder)
        if roots is not None and not any(Path(real).is_relative_to(r) for r in roots):
            raise PermissionError(errno.EPERM, "outside the allowed roots")

    for stray in strays:
        here, there, name = stray.here, stray.there, stray.name
        if away:
            lost(stray.up + name)
            continue
        dirs, files, blind = [], [name], []
        try:
            st = os.lstat(longpath.long(here / name))
            if projectreplica.is_plain_dir(here / name):
                inner_dirs, inner, unclear = _walk(here / name, everything=True)
                dirs = [name, *(os.path.join(name, d) for d in inner_dirs)]
                files = [os.path.join(name, rel) for rel in sorted(inner)]
                blind = [os.path.join(name, rel) for rel in unclear]
            elif not stat.S_ISREG(st.st_mode):
                files, blind = [], [name]
        except OSError:
            files, blind = [], [name]
        for rel in blind:
            lost(stray.up + _shown(rel))
        for rel in files:
            src, dst, shown = here / rel, there / rel, stray.up + _shown(rel)
            try:
                if not _by_plain_dirs(here, rel):
                    raise OSError(errno.ELOOP, "link")
                if src.name not in SKIP_FILES:
                    permitted(dst.parent)
                    if os.path.lexists(longpath.long(dst)):
                        if not _same(src, dst):
                            side = _aside(src, dst).relative_to(there)
                            report.kept_aside.append((shown, stray.up + _shown(str(side))))
                    else:
                        _create(src, dst)
                        report.written.append(shown)
                if not _by_plain_dirs(here, rel):
                    raise OSError(errno.ELOOP, "link")
                _remove_file(longpath.long(src))
            except OSError as exc:
                lost(shown, exc)
        for rel in sorted(dirs, key=len, reverse=True):
            with suppress(OSError):
                if not _by_plain_dirs(here, rel):
                    continue
                os.rmdir(longpath.long(here / rel))  # 里面还有东西就留着
                permitted((there / rel).parent)
                os.makedirs(longpath.long(there / rel), exist_ok=True)
        whole = stray.up + name
        if os.path.lexists(longpath.long(here / name)) and not any(
            s == whole or s.startswith(whole + "/") for s in stuck
        ):
            lost(whole)  # 这一会儿又多出来的
    return stuck


def put_back(replica: Replica, *, completed: bool, allowed=None, final: bool = True) -> Report:
    """放回一次运行的结果。`allowed` 是授权可写的目录（MCP）；None = 整个项目。

    `final` 为假 = 进程还活着、可能接着写（原生会话的 `script_end`，之后还有 `atexit`）：不写完成标记，
    崩溃后仍找得回后来写的；已经处理过的记进 `known`，不会把用户随后删掉的又放回来。

    单个文件失败不影响其余的，也绝不抛：图已经画好了，不能因为放回失败而没有。"""
    holder, project = replica.holder, replica.project
    report, info, seen = Report(), {}, None
    replica.unread = [""]
    try:
        info = _run_info(holder)
        if info is None:
            replica.unread = []
            return report
        run_again(replica)
        if completed:
            (holder / NOTHING_DUE_FILE).unlink(missing_ok=True)
            (holder / PENDING_FILE).unlink(missing_ok=True)
        # 根被脚本换成链接时绝不放回：会把别处的文件写进项目，或把项目里的原件当成「脚本删了」
        check_owned(replica)
        seen = _walk(replica.root)
        replica.unread = [rel for rel, failed in seen[2].items() if failed]
        with _project_lock(project):
            if not project.is_dir():
                raise NotADirectoryError(errno.ENOTDIR, "project is not there")
            # 没跑完的不改写已有文件，另一次运行刚放的也算
            target = _Target(project, allowed, ours=completed)
            _put_back(replica, info, completed, target, seen, report)
            strays = _strays(holder, project, _nest(replica))
            replica.unread += _bring_out(strays, project, allowed, report)
            _supersede(project, holder, info.get("started", 0), report.done)
        _note_result(replica, info, final)
    except (OSError, ValueError, ReplicaUnavailable) as exc:
        LOG.warning("副本里的结果没有全部放回: %s", type(exc).__name__)
        _none_of_the_rest(replica, info or {}, completed, seen, report)
        _name_strays(replica, report)
        with suppress(OSError):
            _note_result(replica, info or {}, final)
    with _locks_guard:
        _kept.pop(holder, None)
        if replica.unsaved or replica.unsure:
            _kept[holder] = _Unsaved(
                project,
                replica.root,
                (info or {}).get("started", 0),
                replica.unsaved,
                replica.unread,
            )
    return report


def _none_of_the_rest(replica: Replica, info, completed, seen, report: Report) -> None:
    """放到一半出了错，或根本没能开始：剩下的都算没放成，一个一个点名。"""
    names = []
    try:
        if seen is not None:
            files = seen[1]
            todo = _todo(replica, info, completed, files, _file_twins(replica, files))
            _owe(replica, _outstanding(todo, report), files)
            names = list(replica.unsaved)
        else:
            names = [rel for rel, ok in _lands(replica.holder, ()).items() if ok]
    except OSError:
        replica.unread = [""]
    if replica.unsure and not names:
        names = [replica.project.name]  # 说不出是哪个文件，也不能一声不吭
    told = {*report.locked, *report.failed}
    report.failed += [n for n in (_shown(rel) for rel in names) if n not in told]


def _name_strays(replica: Replica, report: Report) -> None:
    """放回没做成：写到副本外面的也一个一个点名、留着。已经搬走的不在了，不会再点。"""
    try:
        strays = _strays(replica.holder, replica.project, _nest(replica))
    except OSError:
        replica.unread = [*replica.unread, ""]
        return
    names = [stray.up + stray.name for stray in strays]
    replica.unread = [*replica.unread, *(n for n in names if n not in replica.unread)]
    told = {*report.locked, *report.failed}
    report.failed += [n for n in names if n not in told]


def _shown(rel: str) -> str:
    return rel.replace(os.sep, "/")


def _outstanding(todo, report: Report) -> dict[str, Identity | None]:
    """该放回的里面，拿不出着落的那些。放回与恢复都只用它判断：失败的原因不必一一列举，新增一种也漏不掉。

    有意不放的（`_todo`、`_owed_after_crash`）从一开始就不在 `todo` 里。"""
    done = set(report.done)
    return {rel: base for rel, base in todo if rel not in done}


def _owe(replica: Replica, unsaved: dict, files) -> None:
    replica.unsaved = unsaved
    replica.unsaved_as = {rel: files[rel] for rel in unsaved}


def _remember(holder: Path, files: dict, *, unread=(), only: bool, told: bool) -> None:
    """记下还没放回的。`only` = 除了它们都有着落了，恢复时不再找别的；`unread` = 当时看不清、清单里列不出的地方；
    `told` = 已经提醒过用户。"""
    _write_json(
        holder / PENDING_FILE,
        {"files": list(files.items()), "unread": list(unread), "only": only, "told": told},
    )


def _note_known(replica: Replica, info: dict) -> None:
    known = {*(info.get("known") or ()), *replica.synced, *replica.aside}
    _write_json(replica.holder / writejournal.RUN_FILE, {**info, "known": sorted(known)})


def _note_result(replica: Replica, info: dict, final: bool) -> None:
    """放完了就写完成标记；没放完的写下还差哪些，崩溃后只找回它们，不把用户随后删掉的又放回来。"""
    holder = replica.holder
    if final and not replica.unsaved and not replica.unsure:
        (holder / writejournal.SETTLED_FILE).touch()
        (holder / PENDING_FILE).unlink(missing_ok=True)
        return
    if info:  # 说明读不出来的，不拿残缺的去盖它
        _note_known(replica, info)
    if replica.unsaved or replica.unsure:
        _remember(holder, replica.unsaved, unread=replica.unread, only=False, told=False)
    if not replica.unsure:
        (holder / NOTHING_DUE_FILE).touch()
        if not replica.unsaved:
            (holder / PENDING_FILE).unlink(missing_ok=True)


def _supersede(project: Path, holder: Path, started: int, done) -> None:
    """这几个结果已经有了更新的一份：更早的运行没放成的那些不用再放。持项目锁调用。"""
    done = set(done)
    for other, rec in list(_kept.items()):
        if other == holder or rec.project != project or rec.started > started:
            continue
        gone = done & set(rec.files)
        if not gone:
            continue
        for rel in gone:
            del rec.files[rel]
        with _locks_guard:
            shown = {_shown(rel) for rel in gone}
            _late[project] = [n for n in _late.get(project, ()) if n not in shown]
        if not rec.released:
            continue  # 那次运行还开着：交还时（`keep_unsaved`）再写
        if rec.files or rec.whole:
            with suppress(OSError):
                _remember(other, rec.files, unread=rec.unread, only=not rec.whole, told=True)
        elif erase(other):
            _kept.pop(other, None)


def _trim(root: Path, keep) -> None:
    """只留没放成的那几个文件：不为它们一直占着一整份项目的地方。删不掉的留着，不影响恢复。"""

    def clear(rel_dir: str) -> None:
        with os.scandir(longpath.long(root / rel_dir)) as it:
            entries = list(it)
        for entry in entries:
            rel = os.path.join(rel_dir, entry.name)
            with suppress(OSError):
                if _is_link(entry):
                    continue  # 不跟过去；连同副本一起删时只删链接本身
                if entry.is_dir(follow_symlinks=False):
                    clear(rel)
                    os.rmdir(longpath.long(root / rel))  # 里面还有东西就留着
                elif rel not in keep:
                    _remove_file(longpath.long(root / rel))

    if projectreplica.is_plain_dir(root):
        with suppress(OSError):
            clear("")


def keep_unsaved(replica: Replica) -> None:
    """运行进程确认退出后、交还之前：还有没放回的就留下它们，下次启动再放。绝不抛。"""
    holder = replica.holder
    try:
        _late_strays(replica)
    except (OSError, ValueError, ReplicaUnavailable) as exc:
        LOG.warning("写到项目外面的结果没看清，整份留着: %s", type(exc).__name__)
        replica.unread = [*replica.unread, ""]
        _kept.setdefault(holder, _Unsaved(replica.project, replica.root, 0, {}, replica.unread))
    rec = _kept.get(holder)
    if rec is None:
        return
    try:
        with _project_lock(rec.project):
            if not rec.files and not rec.whole:  # 后来的运行都放成了
                (holder / writejournal.SETTLED_FILE).touch()
                (holder / PENDING_FILE).unlink(missing_ok=True)
                _kept.pop(holder, None)
                return
            rec.released = True
            if not rec.whole:
                check_owned(replica)
                _trim(replica.root, rec.files)
            _remember(holder, rec.files, unread=rec.unread, only=not rec.whole, told=True)
        for old in limit_unsaved([h for h, r in list(_kept.items()) if r.released]):
            _kept.pop(old, None)
    except (OSError, ValueError, ReplicaUnavailable) as exc:
        LOG.warning("没放回的结果没能整理好，整份留着: %s", type(exc).__name__)


def _late_strays(replica: Replica) -> None:
    """放回之后、进程退出之前又写到副本外面的，这时补搬。"""
    holder, project = replica.holder, replica.project
    if replica.unsure or not (strays := _strays(holder, project, _nest(replica))):
        return
    info = _run_info(holder)
    if info is None:  # 绝不放回的那种运行（`forget`）：不留给下一次运行
        for stray in strays:
            path = longpath.long(stray.here / stray.name)
            shutil.rmtree(path) if projectreplica.is_plain_dir(Path(path)) else _remove_file(path)
        return
    check_owned(replica)
    report = Report()
    with _project_lock(project):
        stuck = _bring_out(strays, project, info.get("allowed", ()), report)
    if not stuck:
        return
    tell_later(project, stuck)
    replica.unread = [*replica.unread, *stuck]
    # 完成标记不撤：副本里的都有着落了，撤了会把用户随后删掉的又放回来（`recover` 单看写到外面的）
    rec = _Unsaved(project, replica.root, info.get("started", 0), replica.unsaved, replica.unread)
    _kept[holder] = rec


def _file_twins(replica: Replica, files) -> dict[str, str]:
    return _renamed(
        replica.project,
        sorted(set(replica.synced) - set(files)),
        [f for f in files if f not in replica.synced],
    )


def _landing(holder: Path, info: dict, known):
    """`(相对路径) -> 今天会不会落盘`。没记到的（C 库、子进程写的）按会落盘算。"""
    lands = {} if info.get("native") else _lands(holder, known)
    # 盘不分大小写时，脚本写的 `Fig.png` 就是原来那个 `fig.png`
    folded = {_fold(rel): ok for rel, ok in lands.items()}
    return lambda rel: lands.get(rel, folded.get(_fold(rel), True))


def _todo(replica: Replica, info: dict, completed: bool, files, twins) -> list[tuple[str, object]]:
    """该放回的 `(相对路径, 备副本时原项目那份的身份)`。

    **决定不放**的只有这几种，都在这里：今天本来就不落盘的；没变的、已经另存过的；没跑完的运行改写已有文件；
    改写已有的脚本源码（正在编辑它的是用户）。其余的都要有着落，见 `_outstanding`。"""
    lands = _landing(replica.holder, info, replica.synced)
    todo = []
    for rel in sorted(files):
        pair = replica.synced.get(twins.get(rel, rel))
        if replica.aside.get(rel) == files[rel] or not lands(rel):
            continue
        # 改名会动更改时间：只改了名的，内容没动
        if pair is not None and (pair[1] == files[rel] or _only_renamed(rel, twins, pair, files)):
            continue
        # 我们放进去的数据，只改了权限不算脚本的结果
        was, now = pair[1] if pair else None, files[rel]
        if pair is not None and pair[0] is None and (*was[:2], was[3]) == (*now[:2], now[3]):
            continue
        if pair is not None and rel.lower().endswith(replica.sources):
            continue
        # 上一次放回时脚本已经跑完、只是没放成的，之后没再变过：仍然欠着
        owed = rel in replica.unsaved and replica.unsaved_as.get(rel) == files[rel]
        if pair is not None and not completed and not owed:
            continue
        todo.append((rel, pair[0] if pair is not None else None))
    return todo


def _put_back(replica: Replica, info: dict, completed: bool, target, seen, report: Report) -> None:
    holder, project, root = replica.holder, replica.project, replica.root
    dirs, files, blind = seen
    follows = bool(info.get("native")) and completed  # 原生运行跑完了：改名、删除也照样作用到项目
    dir_twins = _renamed(
        project,
        sorted(replica.dirs - set(dirs)),
        [d for d in sorted(dirs) if d not in replica.dirs],
    )
    twins = _file_twins(replica, files)
    todo = _todo(replica, info, completed, files, twins)
    try:
        _remember(holder, dict(todo), only=False, told=False)
    except OSError as exc:
        # 少了它，中途崩溃后按 `_owed_after_crash` 从宽恢复；不能因此一个都不放
        LOG.warning("放回清单没写成: %s", type(exc).__name__)
    late = set()
    if follows:
        moved = _follow_renames(replica, files, dir_twins, twins, target)
        todo = [(rel, moved.get(rel, base)) for rel, base in todo]
        # 文件换成了同名的文件夹：旧文件不先让开，里面的东西放不进去
        _remove_gone(replica, files, dirs, blind, target, report, only=set(dirs))
        # 文件夹换成了同名的文件：等旧文件夹清掉再放
        late = {rel for rel, _ in todo if rel in replica.dirs}
    for rel in sorted(dirs):
        dst = project / rel
        if rel in replica.dirs:
            continue
        try:
            if not dst.exists() and _blocked_by(project, dst) is None and target.permits(dst):
                dst.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            report.locked.append(_shown(rel))
        except OSError:
            report.failed.append(_shown(rel))

    def place(rel: str, base) -> None:
        conflicts = len(report.kept_aside)
        placed = _place(target, root, rel, base, report)
        if placed is not None:
            replica.synced[rel] = (placed, files[rel])
        elif len(report.kept_aside) > conflicts:
            replica.aside[rel] = files[rel]

    for rel, base in todo:
        if rel not in late:
            place(rel, base)
    if follows:
        _remove_gone(replica, files, dirs, blind, target, report)
        for rel, base in todo:
            if rel in late:
                place(rel, base)
    # 看不成的，脚本把原来的文件或文件夹换成了链接的、新建的链接：不照做，原件留着，但要说一声
    for rel in sorted(blind):
        if blind[rel] or follows or (rel not in replica.dirs and rel not in replica.synced):
            report.failed.append(_shown(rel))
    _owe(replica, _outstanding(todo, report), files)
    target.backups.prune()


def _only_renamed(rel: str, twins: dict, pair, files) -> bool:
    return rel in twins and _moved_as_is(pair[1], files[rel])


def _moved_as_is(before: Identity, now: Identity) -> bool:
    """同一个文件换了名字，内容没动。编号也要一样：两个文件互换名字时，大小和修改时间可能恰好相同。"""
    return before[:2] == now[:2] and before[3] == now[3]


def _follow_renames(replica: Replica, files, dir_twins, twins, target) -> dict[str, Identity]:
    """只改大小写之类的改名，在项目里也改名：内容不动，用户改过的也不会丢。回 `{新名: 放回时的基线}`。

    改没改成，旧名都不再登记：盘上它就是新名那个文件，留着会被当成「脚本删了」。"""
    project = replica.project

    def rename(old: str, new: str) -> None:
        if os.path.basename(old) == os.path.basename(new):
            return  # 改的是上级的名字，上面已经改过了
        try:
            # 紧挨着改名再核一次：还是同一个文件才改，别盖掉刚冒出来的另一个
            if target.permits(project / new) and _entry(project / old) == _entry(project / new):
                os.rename(longpath.long(project / old), longpath.long(project / new))
        except OSError as exc:
            LOG.warning("一个文件没有改名: %s", type(exc).__name__)

    for new in sorted(dir_twins, key=len):
        rename(dir_twins[new], new)
        replica.dirs = (replica.dirs - {dir_twins[new]}) | {new}
    bases = {}
    for new, old in twins.items():
        if old.lower().endswith(replica.sources):
            continue  # 用户正在编辑的脚本：名字和内容都不动
        base, copied = replica.synced[old]
        try:
            clean = target.untouched(project / old, base)
            rename(old, new)
            now = _now(project / new)
        except OSError:
            clean, now = False, None
        bases[new] = now if clean and now is not None else base
        del replica.synced[old]
        # 内容还没放的不能登记成放过了；放好以后由调用方改写
        replica.synced[new] = (
            bases[new],
            files[new] if _moved_as_is(copied, files[new]) else copied,
        )
    return bases


class _Target:
    def __init__(self, project: Path, allowed=None, *, ours: bool = True):
        self.project = project
        #: 我们自己刚放的算不算「用户没动过」。恢复旧运行时不算：那可能是更新的一次运行放的
        self.ours = ours
        self.allowed = None if allowed is None else [os.path.realpath(a) for a in allowed]
        self.backups = _Backups(project)

    def untouched(self, path: Path, base) -> bool:
        return _untouched(path, base, self.ours)

    def permits(self, dst: Path) -> bool:
        if not _contained(self.project, dst):
            return False
        parent = Path(os.path.realpath(dst.parent))
        return self.allowed is None or any(parent.is_relative_to(a) for a in self.allowed)


def _place(target: _Target, root: Path, rel: str, base, report: Report):
    """放一个文件，回它在项目里的新身份；没放（冲突、不许、失败）回 None。有着落的记进 `report.done`。只有它自己受累，绝不因 `OSError` 停下。"""
    try:
        return _place_one(target, root, rel, base, report)
    except OSError as exc:
        # `atomicio` 把原因包了一层
        if isinstance(exc, PermissionError) or isinstance(exc.__cause__, PermissionError):
            report.locked.append(_shown(rel))
        else:
            report.failed.append(_shown(rel))
        LOG.warning("一个结果文件没有放回: %s %s", type(exc).__name__, exc.errno)
        return None


def _place_one(target: _Target, root: Path, rel: str, base, report: Report):
    project = target.project
    src, dst, shown = root / rel, project / rel, _shown(rel)
    if (blocker := _blocked_by(project, dst)) is not None:
        side = _aside_folder(blocker) / dst.relative_to(blocker)
        _place_beside(target, src, side, shown, rel, report)
        return None
    if not target.permits(dst):
        report.failed.append(shown)
        return None
    conflict = not target.untouched(dst, base)
    if conflict and _same(src, dst):
        report.done.append(rel)
        return _now(dst)
    if not conflict:
        if _now(dst) is None:
            try:
                _create(src, dst)
            except FileExistsError:
                conflict = True
        else:
            conflict = not _replace(target, rel, src, base)
    if conflict:
        side = _aside(src, dst)
        report.done.append(rel)
        report.kept_aside.append((shown, _shown(os.path.relpath(side, project))))
        return None
    report.done.append(rel)
    report.written.append(shown)
    placed = _now(dst)
    if placed is not None:
        _ours[os.path.normcase(str(dst))] = placed
    return placed


def _place_beside(target: _Target, src: Path, side: Path, shown: str, rel: str, report) -> None:
    """该放的地方被用户的同名文件挡住了：整个文件夹另存到旁边。"""
    if not target.permits(side):
        report.failed.append(shown)
        return
    try:
        _create(src, side)
    except FileExistsError:
        if not _same(src, side):
            side = _aside(src, side)
    report.done.append(rel)
    report.kept_aside.append((shown, _shown(os.path.relpath(side, target.project))))


class _Changed(Exception):
    """动手前最后一眼：用户刚改了。"""


def _replace(target: _Target, rel: str, src: Path, base) -> bool:
    """备份 → 复核 → 原子替换。复核时发现用户刚改了就回 False，不碰它。目标被占用要重试时，每次都重新复核。"""
    dst = target.project / rel
    if not os.stat(longpath.long(dst)).st_mode & stat.S_IWUSR:
        raise PermissionError(errno.EACCES, "read-only", str(dst))  # 直接写它今天也会被拒
    target.backups.keep(target.project, rel)
    tmp = _stage(src, dst)

    def swap() -> None:
        if not target.untouched(dst, base):
            raise _Changed
        os.replace(longpath.long(tmp), longpath.long(dst))

    try:
        atomicio.retry_windows_replace(swap)
        return True
    except _Changed:
        return False
    finally:
        atomicio._discard(tmp)  # noqa: SLF001


def _remove_gone(replica: Replica, files, dirs, blind, target: _Target, report, only=None) -> None:
    """原生运行今天真的会删：副本里没了、用户又没动过的，备份后删掉。`only` = 这一趟只删这些。

    看不清的那几处底下不算没了；只是改了名的，`_follow_renames` 已经不登记旧名了。"""
    project = replica.project
    for rel in sorted(set(replica.synced) - set(files)):
        dst = project / rel
        if (only is not None and rel not in only) or rel.lower().endswith(replica.sources):
            continue
        if any(_under(rel, b) for b in blind):
            continue
        base = replica.synced[rel][0]
        try:
            if not target.permits(dst) or _now(dst) is None or not target.untouched(dst, base):
                continue
            target.backups.keep(project, rel)
            if not target.untouched(dst, base):
                continue  # 备份的这一会儿用户又存了一版
            os.unlink(longpath.long(dst))
        except OSError as exc:
            LOG.warning("一个文件没有删掉: %s", type(exc).__name__)
            continue
        report.removed.append(rel.replace(os.sep, "/"))
        del replica.synced[rel]
    if only is not None:
        return
    for rel in sorted(set(replica.dirs) - set(dirs), key=len, reverse=True):
        if any(_under(rel, b) for b in blind):
            continue
        try:
            if target.permits(project / rel):
                os.rmdir(longpath.long(project / rel))  # 里面还有东西就留着
        except OSError:
            pass


def recover(holder: Path) -> Report | None:
    """上次崩溃时留下的一份：把该放回的重新比较一遍再放。

    没有全部保住的 `keep` 为真；读不了、看不清就抛：都不许删，下次再试。"""
    info = _run_info(holder)
    if info is None:
        return None
    project, nest = Path(info["project"]), int(info.get("nest", 0))
    settled = (holder / writejournal.SETTLED_FILE).exists()
    strays = _strays(holder, project, nest)
    if settled and not strays:
        return None
    # 按名字认：脚本可能在旁边另建了文件夹。链接不认：跟过去会把别处的文件写进项目
    levels = [figcapture.COPY_NEST] * nest + [projectreplica.root_name(project)]
    root = holder.joinpath(*levels)
    found = all(
        projectreplica.is_plain_dir(holder.joinpath(*levels[:n])) for n in range(1, len(levels) + 1)
    )
    if not found and not strays:
        return None
    # 不跟链接：只认真在副本里的
    _, present, blind = _walk(root) if found else ([], {}, {"": True})
    pending = _pending(holder) or {"files": [], "unread": [""]}
    told, only = bool(pending.get("told")), bool(pending.get("only"))
    todo = [(rel, tuple(base) if base else None) for rel, base in pending["files"]]
    if settled:
        todo, only = [], True  # 副本里的都有着落了，只剩写到外面的
    if not only:
        # 跑完了、清单却没写成，或当时有看不清的地方：那些地方从宽
        due = not (holder / NOTHING_DUE_FILE).exists()
        wide = pending.get("unread", ()) if due else ()
        listed = {rel for rel, _ in todo}
        todo += [
            t for t in _owed_after_crash(holder, project, present, info, wide) if t[0] not in listed
        ]
    unread = [rel for rel, failed in blind.items() if failed]
    todo = [t for t in todo if t[0] in present or any(_under(t[0], b) for b in unread)]
    report, there = Report(), project.is_dir()
    if there:
        # 没写明范围的一个也不放
        target = _Target(project, info.get("allowed", ()), ours=False)
        with _project_lock(project):
            for rel, base in todo:
                _place(target, root, rel, base, report)
            target.backups.prune()
            _supersede(project, holder, info.get("started", 0), report.done)
    # 项目不在时也要数：只写到副本外面的那些，别处都没有记
    with _project_lock(project):
        unread += _bring_out(strays, project, info.get("allowed", ()), report)
    lost = _outstanding(todo, report)
    if not lost and not unread:
        return report
    report.keep = True
    _kept[holder] = _Unsaved(project, root, info.get("started", 0), lost, unread, released=True)
    if there and not told:
        tell_later(project, [_shown(rel) for rel in (*lost, *unread) if rel] + report.failed)
    if unread:
        known = sorted({*(info.get("known") or ()), *report.done})
        _write_json(holder / writejournal.RUN_FILE, {**info, "known": known})
    else:
        _trim(root, lost)
    _remember(holder, lost, unread=unread, only=not unread, told=told or there)
    return report


def _owed_after_crash(holder: Path, project: Path, present, info: dict, wide):
    """清单之外还该放的 `[(相对路径, 基线)]`。

    没跑完的运行：只有备副本时项目里还没有的（不改写已有文件，维护者裁决）。
    `wide` = 跑完了、清单却说不清的那几处（空串 = 全部）：改写过的已有文件也要，但不知道原件当时什么样，只另存在旁边。
    改写已有的脚本源码始终不放。"""
    known = set(info.get("known") or ())
    folded = {_fold(rel) for rel in known}
    lands = _landing(holder, info, known)
    try:
        then = json.loads((holder / figcapture.COPY_BASELINE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        then = {}  # 说不出哪些没动过：都当改过，和项目里一样的不会另存
    then.update(info.get("provided") or {})  # 我们放进去的数据：没变就不是脚本的结果
    owed: list[tuple[str, Identity | None]] = []
    for rel in sorted(present):
        if not lands(rel):
            continue
        # 盘不分大小写时，`Fig.png` 就是原来那个 `fig.png`，不算新的
        old = rel in known or (
            _fold(rel) in folded and os.path.lexists(longpath.long(project / rel))
        )
        if not old:
            owed.append((rel, None))
        elif (
            any(top == "" or _under(rel, top) for top in wide)
            and not rel.lower().endswith(tuple(info.get("sources") or (".py",)))
            and then.get(rel) != list(present[rel][:2])
        ):
            owed.append((rel, UNKNOWN_BASE))
    return owed
