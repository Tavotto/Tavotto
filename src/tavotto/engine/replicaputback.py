"""脚本跑完后，把副本里的结果放回原项目（ADR 0255 第三期）。

三方比较：基线 = 备副本那一刻（`Replica.synced`）；副本相对基线变了的才看，原项目相对基线也变了就是冲突。

* **用户的改动从不覆盖**：冲突时用户那份不动，脚本那份另存为旁边的 `<名字>_script<后缀>`。
* 改写已有文件之前先留一份备份（`script_backups/`，每个项目至多 `KEEP_BACKUPS` 次）；新文件用排他创建。
* 没跑完的运行只放回新文件：算了几小时的结果不丢，半截的改写不覆盖原件。
* 新名旧名在盘上是同一个文件时（只改大小写、只换 Unicode 写法），是改名，不是「删一个、建一个」。
* 看不清的（列不出的文件夹、换成了链接的）一律不当成删除。
* 中断后不续写旧清单，重新比较一遍——每一步都可以重做。

纯标准库。
"""

from __future__ import annotations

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
from dataclasses import dataclass, field
from pathlib import Path

from . import atomicio, config, longpath, winchangetime, writejournal
from .projectreplica import (
    SKIP_DIRS,
    SKIP_FILES,
    Identity,
    Replica,
    ReplicaUnavailable,
    _identity,
    _is_link,
    check_owned,
)

LOG = logging.getLogger("tavotto.engine")
BACKUP_DIRNAME = "script_backups"
KEEP_BACKUPS = 10
#: 动手前写下要放回哪些、各自的基线；放完写 `SETTLED_FILE`。只有前者 = 上次放到一半
PENDING_FILE = "putback.json"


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


_locks_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}
#: 我们自己放进项目的文件此刻的身份：两次运行先后写同一个文件，不能把上一次的结果当成用户的修改
_ours: dict[str, Identity] = {}


def _project_lock(project: Path) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(os.path.normcase(str(project)), threading.Lock())


def forget(replica: Replica) -> None:
    """这次运行的结果绝不放回：上一次留下的说明与清单先删掉，删不掉就抛。完成标记留着。"""
    for name in (writejournal.RUN_FILE, writejournal.JOURNAL_FILE, PENDING_FILE):
        (replica.root.parent / name).unlink(missing_ok=True)


def start(replica: Replica, *, relative_lands: bool, native: bool, allowed=None) -> None:
    """一次运行开始前写下说明；没有它，运行进程不记账、事后也不放回。`allowed` 同 `put_back`：崩溃后恢复要守同一个范围。"""
    holder = replica.root.parent
    for name in (writejournal.JOURNAL_FILE, writejournal.SETTLED_FILE, PENDING_FILE):
        (holder / name).unlink(missing_ok=True)
    (holder / writejournal.RUN_FILE).write_text(
        json.dumps(
            {
                "project": str(replica.project),
                "relative_lands": relative_lands,
                "native": native,
                # 原生运行没有记账：崩溃后靠它分出哪些是脚本新写的
                "known": sorted(replica.synced) if native else [],
                "allowed": None if allowed is None else [os.path.realpath(a) for a in allowed],
            }
        ),
        encoding="utf-8",
    )


def _run_info(holder: Path) -> dict | None:
    try:
        info = json.loads((holder / writejournal.RUN_FILE).read_text(encoding="utf-8"))
        return info if isinstance(info, dict) and info.get("project") else None
    except (OSError, ValueError):
        return None


def _under(rel: str, top: str) -> bool:
    return rel == top or rel.startswith(top + os.sep)


def _lands(holder: Path, known) -> dict[str, bool]:
    """读记账：`{相对路径: 今天会不会落盘}`。改名带着来历走；改名前就在项目里的原件，挪到哪都不放回。"""
    lands: dict[str, bool] = {}
    # 今天被接住（没落盘）的路径，后来的 `open('w')` 也接着进覆盖层
    caught: set[str] = set()
    try:
        lines = (holder / writejournal.JOURNAL_FILE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return lands
    for line in lines:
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


def _walk(root: Path) -> tuple[list[str], dict[str, Identity], set[str]]:
    """副本此刻的目录、普通文件、看不清的。链接与特殊文件不放回，版本库、环境、缓存也不放回。

    「看不清的」是链接、特殊文件、列不出来的文件夹：在它们底下找不到的，不等于脚本删了。根都列不出来就抛。"""
    dirs: list[str] = []
    files: dict[str, Identity] = {}
    blind: set[str] = set()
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
            blind.add(rel_dir)
            continue
        for entry in entries:
            rel = os.path.join(rel_dir, entry.name)
            try:
                if _is_link(entry):
                    blind.add(rel)
                elif entry.is_dir(follow_symlinks=False):
                    if entry.name not in SKIP_DIRS:
                        dirs.append(rel)
                        stack.append(rel)
                elif entry.name not in SKIP_FILES:
                    st = os.stat(entry.path, follow_symlinks=False)
                    if stat.S_ISREG(st.st_mode):
                        files[rel] = _identity(st, changed.get(entry.name))
                    else:
                        blind.add(rel)
            except OSError:
                blind.add(rel)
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


def _untouched(path: Path, base: Identity | None) -> bool:
    """用户没动过：和备副本时一样，或者现在这份就是我们自己刚放进去的。"""
    now = _now(path)
    if now is not None and _ours.get(os.path.normcase(str(path))) == now:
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

    def keep(self, project: Path, rel: str) -> None:
        if self.dir is None:
            self.dir = self.root / f"{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() % 10**9:09d}"
        dest = self.dir / rel
        os.makedirs(longpath.long(dest.parent), mode=0o700, exist_ok=True)
        shutil.copy2(longpath.long(project / rel), longpath.long(dest))
        atomicio.fsync_file(dest)

    def prune(self) -> None:
        if self.dir is None:
            return
        try:
            olds = sorted(p for p in self.root.iterdir() if p.is_dir())[:-KEEP_BACKUPS]
        except OSError:
            return
        for old in olds:
            shutil.rmtree(longpath.long(old), ignore_errors=True)


def put_back(replica: Replica, *, completed: bool, allowed=None, final: bool = True) -> Report:
    """放回一次运行的结果。`allowed` 是授权可写的目录（MCP）；None = 整个项目。

    `final` 为假 = 进程还活着、可能接着写（原生会话的 `script_end`，之后还有 `atexit`）：不写完成标记，
    崩溃后仍找得回后来写的；已经处理过的记进 `known`，不会把用户随后删掉的又放回来。

    单个文件失败不影响其余的，也绝不抛：图已经画好了，不能因为放回失败而没有。"""
    holder, project, root = replica.root.parent, replica.project, replica.root
    report = Report()
    info = _run_info(holder)
    if info is None or not project.is_dir():
        return report
    try:
        # 根被脚本换成链接时绝不放回：会把别处的文件写进项目，或把项目里的原件当成「脚本删了」
        check_owned(replica)
        dirs, files, blind = _walk(root)
        with _project_lock(project):
            _put_back(
                replica, info, completed, _Target(project, allowed), (dirs, files, blind), report
            )
            if final:
                (holder / writejournal.SETTLED_FILE).touch()
            else:
                info["known"] = sorted(
                    {*(info.get("known") or ()), *replica.synced, *replica.aside}
                )
                atomicio.write_bytes(
                    holder / writejournal.RUN_FILE, json.dumps(info).encode("utf-8")
                )
            (holder / PENDING_FILE).unlink(missing_ok=True)
    except (OSError, ReplicaUnavailable) as exc:
        LOG.warning("副本里的结果没有全部放回: %s", type(exc).__name__)
    return report


def _put_back(replica: Replica, info: dict, completed: bool, target, seen, report: Report) -> None:
    holder, project, root = replica.root.parent, replica.project, replica.root
    dirs, files, blind = seen
    native = bool(info.get("native"))
    follows = native and completed  # 原生运行跑完了：改名、删除也照样作用到项目
    lands = {} if native else _lands(holder, replica.synced)
    # 盘不分大小写时，脚本写的 `Fig.png` 就是原来那个 `fig.png`
    folded = {_fold(rel): ok for rel, ok in lands.items()}
    dir_twins = _renamed(
        project,
        sorted(replica.dirs - set(dirs)),
        [d for d in sorted(dirs) if d not in replica.dirs],
    )
    twins = _renamed(
        project,
        sorted(set(replica.synced) - set(files)),
        [f for f in files if f not in replica.synced],
    )
    todo = []
    for rel in sorted(files):
        pair = replica.synced.get(twins.get(rel, rel))
        if replica.aside.get(rel) == files[rel]:
            continue
        if not lands.get(rel, folded.get(_fold(rel), True)):
            continue
        # 改名会动更改时间：只改了名的，内容没动
        if pair is not None and (pair[1] == files[rel] or _only_renamed(rel, twins, pair, files)):
            continue
        todo.append((rel, pair[0] if pair is not None else None))
    try:
        (holder / PENDING_FILE).write_text(
            json.dumps({"completed": completed, "files": todo}), encoding="utf-8"
        )
    except OSError as exc:
        # 少了它，只是中途崩溃时恢复得粗一些；不能因此一个都不放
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
        if rel in replica.dirs or dst.exists() or _blocked_by(project, dst) is not None:
            continue
        try:
            if target.permits(dst):
                dst.mkdir(parents=True, exist_ok=True)
        except PermissionError:
            report.locked.append(rel.replace(os.sep, "/"))
        except OSError:
            report.failed.append(rel.replace(os.sep, "/"))

    def place(rel: str, base) -> None:
        conflicts = len(report.kept_aside)
        placed = _place(target, root, rel, base, completed, report)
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
        # 脚本把原来的文件或文件夹换成了链接：不照做，原件留着，但要说一声
        for rel in sorted(blind):
            if rel in replica.dirs or rel in replica.synced:
                report.failed.append(rel.replace(os.sep, "/"))
    target.backups.prune()


def _only_renamed(rel: str, twins: dict, pair, files) -> bool:
    return rel in twins and pair[1][:2] == files[rel][:2]


def _follow_renames(replica: Replica, files, dir_twins, twins, target) -> dict[str, Identity]:
    """只改大小写之类的改名，在项目里也改名：内容不动，用户改过的也不会丢。回 `{新名: 放回时的基线}`。

    改没改成，旧名都不再登记：盘上它就是新名那个文件，留着会被当成「脚本删了」。"""
    project = replica.project

    def rename(old: str, new: str) -> None:
        if os.path.basename(old) == os.path.basename(new):
            return  # 改的是上级的名字，上面已经改过了
        try:
            if target.permits(project / new):
                os.rename(longpath.long(project / old), longpath.long(project / new))
        except OSError as exc:
            LOG.warning("一个文件没有改名: %s", type(exc).__name__)

    for new in sorted(dir_twins, key=len):
        rename(dir_twins[new], new)
        replica.dirs = (replica.dirs - {dir_twins[new]}) | {new}
    bases = {}
    for new, old in twins.items():
        if old.endswith(".py"):
            continue  # 用户正在编辑的脚本：名字和内容都不动
        base, copied = replica.synced[old]
        clean = _untouched(project / old, base)
        rename(old, new)
        now = _now(project / new)
        bases[new] = now if clean and now is not None else base
        del replica.synced[old]
        # 内容还没放的不能登记成放过了；放好以后由调用方改写
        replica.synced[new] = (bases[new], files[new] if copied[:2] == files[new][:2] else copied)
    return bases


class _Target:
    def __init__(self, project: Path, allowed=None):
        self.project = project
        self.allowed = None if allowed is None else [os.path.realpath(a) for a in allowed]
        self.backups = _Backups(project)

    def permits(self, dst: Path) -> bool:
        if not _contained(self.project, dst):
            return False
        parent = Path(os.path.realpath(dst.parent))
        return self.allowed is None or any(parent.is_relative_to(a) for a in self.allowed)


def _place(target: _Target, root: Path, rel: str, base, completed: bool, report: Report):
    """放一个文件，回它在项目里的新身份；没放（冲突、不许、失败）回 None。"""
    project = target.project
    src, dst, shown = root / rel, project / rel, rel.replace(os.sep, "/")
    # 改写已有的脚本源码：正在编辑它的是用户，不放
    if base is not None and (not completed or rel.endswith(".py")):
        return None
    if (blocker := _blocked_by(project, dst)) is not None:
        side = _aside_folder(blocker) / dst.relative_to(blocker)
        return _place_beside(target, src, side, shown, report)
    if not target.permits(dst):
        report.failed.append(shown)
        return None
    try:
        conflict = not _untouched(dst, base)
        if conflict and _same(src, dst):
            return _now(dst)
        if not conflict:
            if _now(dst) is None:
                try:
                    _create(src, dst)
                except FileExistsError:
                    conflict = True
            elif not completed:
                return None
            else:
                conflict = not _replace(target, rel, src, base)
        if conflict:
            side = os.path.relpath(_aside(src, dst), project).replace(os.sep, "/")
            report.kept_aside.append((shown, side))
            return None
    except OSError as exc:
        _not_placed(exc, shown, report)
        return None
    report.written.append(shown)
    placed = _now(dst)
    if placed is not None:
        _ours[os.path.normcase(str(dst))] = placed
    return placed


def _not_placed(exc: OSError, shown: str, report: Report) -> None:
    # `atomicio` 把原因包了一层
    if isinstance(exc, PermissionError) or isinstance(exc.__cause__, PermissionError):
        report.locked.append(shown)
    else:
        LOG.warning("一个结果文件没有放回: %s", type(exc).__name__)
        report.failed.append(shown)


def _place_beside(target: _Target, src: Path, side: Path, shown: str, report: Report) -> None:
    """该放的地方被用户的同名文件挡住了：整个文件夹另存到旁边。"""
    try:
        if not target.permits(side):
            report.failed.append(shown)
            return
        try:
            _create(src, side)
        except FileExistsError:
            if not _same(src, side):
                side = _aside(src, side)
        saved = os.path.relpath(side, target.project).replace(os.sep, "/")
        report.kept_aside.append((shown, saved))
    except OSError as exc:
        _not_placed(exc, shown, report)


def _replace(target: _Target, rel: str, src: Path, base) -> bool:
    """备份 → 复核 → 原子替换。复核时发现用户刚改了就回 False，不碰它。"""
    dst = target.project / rel
    if not os.stat(longpath.long(dst)).st_mode & stat.S_IWUSR:
        raise PermissionError(errno.EACCES, "read-only", str(dst))  # 直接写它今天也会被拒
    target.backups.keep(target.project, rel)
    tmp = _stage(src, dst)
    try:
        if not _untouched(dst, base):
            return False
        atomicio.retry_windows_replace(lambda: os.replace(longpath.long(tmp), longpath.long(dst)))
        return True
    finally:
        atomicio._discard(tmp)  # noqa: SLF001


def _remove_gone(replica: Replica, files, dirs, blind, target: _Target, report, only=None) -> None:
    """原生运行今天真的会删：副本里没了、用户又没动过的，备份后删掉。`only` = 这一趟只删这些。

    看不清的那几处底下不算没了；只是改了名的，`_follow_renames` 已经不登记旧名了。"""
    project = replica.project
    for rel in sorted(set(replica.synced) - set(files)):
        dst = project / rel
        if (only is not None and rel not in only) or rel.endswith(".py"):
            continue
        if any(_under(rel, b) for b in blind) or not target.permits(dst):
            continue
        if _now(dst) is None or not _untouched(dst, replica.synced[rel][0]):
            continue
        try:
            target.backups.keep(project, rel)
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
    """上次崩溃时留下的一份。放到一半的按清单重新比较一遍；还没跑完的没有基线，只放脚本新写出来、项目里没有的。"""
    info = _run_info(holder)
    if info is None or (holder / writejournal.SETTLED_FILE).exists():
        return None
    project = Path(info["project"])
    with os.scandir(longpath.long(holder)) as it:
        # 链接不认：跟过去会把别处的文件写进项目
        root = next(
            (holder / e.name for e in it if not _is_link(e) and e.is_dir(follow_symlinks=False)),
            None,
        )
    if root is None or not project.is_dir():
        return None
    present = _walk(root)[1]  # 不跟链接：只认真在副本里的
    completed, todo = False, None
    try:
        pending = json.loads((holder / PENDING_FILE).read_text(encoding="utf-8"))
        completed = bool(pending["completed"])
        todo = [(rel, tuple(base) if base else None) for rel, base in pending["files"]]
    except (OSError, ValueError, KeyError, TypeError):
        todo = None
    fresh = []
    if info.get("native"):  # 放到一半时脚本可能还在写：清单之外新冒出来的也要
        listed = {rel for rel, _ in todo or ()}
        fresh = sorted(set(present) - set(info.get("known") or ()) - listed)
    elif todo is None:
        fresh = [rel for rel, ok in sorted(_lands(holder, ()).items()) if ok]
    todo = [*(todo or ()), *((rel, None) for rel in fresh if not (project / rel).exists())]
    report = Report()
    target = _Target(project, info.get("allowed", ()))  # 没写明范围的一个也不放
    with _project_lock(project):
        for rel, base in todo:
            if rel in present:
                _place(target, root, rel, base, completed, report)
        target.backups.prune()
    return report
