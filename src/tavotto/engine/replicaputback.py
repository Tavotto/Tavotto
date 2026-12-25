"""脚本跑完后，把副本里的结果放回原项目（ADR 0255 第三期）。

三方比较：基线 = 备副本那一刻（`Replica.synced`）；副本相对基线变了的才看，原项目相对基线也变了就是冲突。

* **用户的改动从不覆盖**：冲突时用户那份不动，脚本那份另存为旁边的 `<名字>_script<后缀>`。
* 改写已有文件之前先留一份备份（`script_backups/`，每个项目至多 `KEEP_BACKUPS` 次）；新文件用排他创建。
* 没跑完的运行只放回新文件：算了几小时的结果不丢，半截的改写不覆盖原件。
* 中断后不续写旧清单，重新比较一遍——每一步都可以重做。

纯标准库。
"""

from __future__ import annotations

import filecmp
import json
import logging
import os
import shutil
import stat
import threading
import time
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


_locks_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}
#: 我们自己放进项目的文件此刻的身份：两次运行先后写同一个文件，不能把上一次的结果当成用户的修改
_ours: dict[str, Identity] = {}


def _project_lock(project: Path) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(os.path.normcase(str(project)), threading.Lock())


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


def _walk(root: Path) -> tuple[list[str], dict[str, Identity]]:
    """副本此刻的目录与普通文件。链接与特殊文件不放回，版本库、环境、缓存也不放回。"""
    dirs: list[str] = []
    files: dict[str, Identity] = {}
    stack = [""]
    while stack:
        rel_dir = stack.pop()
        changed = winchangetime.of_directory(longpath.extended(root / rel_dir))
        with os.scandir(longpath.long(root / rel_dir)) as it:
            for entry in it:
                rel = os.path.join(rel_dir, entry.name)
                if _is_link(entry):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in SKIP_DIRS:
                        dirs.append(rel)
                        stack.append(rel)
                    continue
                st = os.stat(entry.path, follow_symlinks=False)
                if entry.name not in SKIP_FILES and stat.S_ISREG(st.st_mode):
                    files[rel] = _identity(st, changed.get(entry.name))
    return dirs, files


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
    dst.parent.mkdir(parents=True, exist_ok=True)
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
        for old in sorted(p for p in self.root.iterdir() if p.is_dir())[:-KEEP_BACKUPS]:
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
    native = bool(info.get("native"))
    try:
        # 根被脚本换成链接时绝不放回：会把别处的文件写进项目，或把项目里的原件当成「脚本删了」
        check_owned(replica)
        lands = {} if native else _lands(holder, replica.synced)
        dirs, files = _walk(root)
        todo = []
        # 盘不分大小写时，脚本写的 `Fig.png` 就是原来那个 `fig.png`
        folded = {rel.casefold(): ok for rel, ok in lands.items()}
        for rel in sorted(files):
            pair = replica.synced.get(rel)
            if replica.aside.get(rel) == files[rel]:
                continue
            if (pair is not None and pair[1] == files[rel]) or not lands.get(
                rel, folded.get(rel.casefold(), True)
            ):
                continue
            todo.append((rel, pair[0] if pair is not None else None))
        target = _Target(project, allowed)
        with _project_lock(project):
            (holder / PENDING_FILE).write_text(
                json.dumps({"completed": completed, "files": todo}), encoding="utf-8"
            )
            for rel in sorted(dirs):
                dst = project / rel
                if rel not in replica.dirs and not dst.exists() and target.permits(dst):
                    dst.mkdir(parents=True, exist_ok=True)
            for rel, base in todo:
                conflicts = len(report.kept_aside)
                placed = _place(target, root, rel, base, completed, report)
                if placed is not None:
                    replica.synced[rel] = (placed, files[rel])
                elif len(report.kept_aside) > conflicts:
                    replica.aside[rel] = files[rel]
            if native and completed:
                _remove_gone(replica, files, dirs, target, report)
            target.backups.prune()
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
    if not target.permits(dst):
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
    except PermissionError:
        report.locked.append(shown)
        return None
    except OSError as exc:
        # `atomicio` 把原因包了一层
        if isinstance(exc.__cause__, PermissionError):
            report.locked.append(shown)
        else:
            LOG.warning("一个结果文件没有放回: %s", type(exc).__name__)
        return None
    report.written.append(shown)
    placed = _now(dst)
    if placed is not None:
        _ours[os.path.normcase(str(dst))] = placed
    return placed


def _replace(target: _Target, rel: str, src: Path, base) -> bool:
    """备份 → 复核 → 原子替换。复核时发现用户刚改了就回 False，不碰它。"""
    dst = target.project / rel
    target.backups.keep(target.project, rel)
    tmp = _stage(src, dst)
    try:
        if not _untouched(dst, base):
            return False
        atomicio.retry_windows_replace(lambda: os.replace(longpath.long(tmp), longpath.long(dst)))
        return True
    finally:
        atomicio._discard(tmp)  # noqa: SLF001


def _remove_gone(replica: Replica, files, dirs, target: _Target, report) -> None:
    """原生运行今天真的会删：副本里没了、用户又没动过的，备份后删掉。"""
    project = replica.project
    for rel in sorted(set(replica.synced) - set(files)):
        dst = project / rel
        if rel.endswith(".py") or not target.permits(dst):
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
    for rel in sorted(set(replica.dirs) - set(dirs), key=len, reverse=True):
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
