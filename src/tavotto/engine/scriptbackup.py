"""改用户脚本之前的备份、原子替换与历史（ADR 0110 §五；ADR 0094 §六 / §八 的单文件部分）。

Tavotto 只在用户**亲手发起、看过逐行 diff、勾选确认**之后改脚本（改写数据路径，ADR 0110；将来的
写回脚本，ADR 0094）。本模块是这两者共用的底座，只管「一份脚本文件」：

* `resolve()` —— 写哪个文件由服务端按项目 + 项目相对路径决定（`projectenv.contained_path`），并拒绝
  符号链接（脚本或它在项目内的任一父目录）、硬链接、没有写权限的目录；
* `replace()` —— 先把**原字节**备份到两处（项目内 `tavottofile/script-backups/` 与数据目录镜像），两处都
  落盘之后才原子替换原件（保留权限位）。任何一步失败原件逐字节不变；
* `history()` / `load()` —— 按脚本列出备份、取回某一份的原字节与记录。

只动一份文件，所以不需要 0094 §五.7 的跨文件日志：备份在替换之前落盘，崩在两者之间只多一份备份，
`history()` 按「磁盘此刻的 sha256 等不等于记录里的 after」标出它从未生效。

纯标准库（Flask 父进程侧）。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import Callable

from .. import __version__
from . import atomicio, projectenv, projectroot, scriptlock
from .runtime import CREATE_NO_WINDOW

#: 稳定错误码（协议契约；`tests/test_error_codes.py` 读这张表）。
ERROR_SCRIPT_NOT_FOUND = "script_not_found"
ERROR_SCRIPT_IS_SYMLINK = "script_is_symlink"
ERROR_SCRIPT_HARDLINKED = "script_hardlinked"
ERROR_SCRIPT_READONLY = "script_readonly"
ERROR_SCRIPT_CHANGED = "script_changed_since_preview"
ERROR_BACKUP_FAILED = "script_backup_failed"
ERROR_REPLACE_FAILED = "script_replace_failed"
ERROR_BACKUP_UNKNOWN = "script_backup_unknown"
ERROR_SCRIPT_BUSY = "script_busy"
#: 项目里的备份目录（`tavottofile/script-backups/` 或它下面的那一级）是符号链接 / 不在项目里：写过去就落到
#: 项目外了——拒绝，脚本不改
ERROR_BACKUP_UNSAFE = "script_backup_unsafe"
ERROR_CODES = (
    ERROR_SCRIPT_BUSY,
    ERROR_SCRIPT_NOT_FOUND,
    ERROR_SCRIPT_IS_SYMLINK,
    ERROR_SCRIPT_HARDLINKED,
    ERROR_SCRIPT_READONLY,
    ERROR_SCRIPT_CHANGED,
    ERROR_BACKUP_FAILED,
    ERROR_REPLACE_FAILED,
    ERROR_BACKUP_UNKNOWN,
    ERROR_BACKUP_UNSAFE,
)

#: 每份脚本保留多少条非 pristine 备份（与 AI 快照同一个数，ADR 0094 §六）。
KEEP_RECENT = 20
PROJECT_DIRNAME = "script-backups"
#: 备份目录名里可读前半的上限（UTF-8 字节）；加上 `-` 与 12 位哈希仍远低于常见的 255 字节单段上限
SLUG_READABLE_MAX_BYTES = 96
ORIGINAL_NAME = "original.py"
META_NAME = "meta.json"


def _original_name(script: str) -> str:
    return "original.R" if Path(script).suffix.lower() == ".r" else ORIGINAL_NAME


#: 备份状态：磁盘此刻就是这份备份记下的「改后」/ 还是「改前」（从未生效或已复原）/ 两者都不是。
STATE_CURRENT = "current"
STATE_BEFORE = "before"
STATE_CHANGED = "changed"


class ScriptEditError(Exception):
    def __init__(self, code: str, message: str, **params):
        super().__init__(message)
        self.code = code
        self.params = params


@dataclasses.dataclass(frozen=True)
class Store:
    """一个项目的两处备份位置。`project_dir` 在项目内（随项目走、用户看得见），`mirror_dir` 在数据目录
    （用户删了 `tavottofile/`、`git clean -fdx`、同步盘冲掉时仍在）。路径只由调用方（app）给出。"""

    root: Path
    project_dir: Path
    mirror_dir: Path


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def slug_of(script: str) -> str:
    """项目相对路径 → 备份目录名（一层、不含分隔符）：可读的前半 + 规范化相对路径的哈希。

    只有前半会撞名（`a/b.py` 与 `a__b.py` 都是 `a__b.py`）：两份脚本的备份混进一个目录，第二份的第一次
    备份不被当成 pristine、还会被共用的 20 条上限裁掉（Codex 评 #730 P2）。哈希那段让不同路径永不同名。
    """
    norm = script.replace("\\", "/").strip("/")
    readable = re.sub(r"[^\w.\-一-鿿]+", "_", norm.replace("/", "__")) or "_"
    # 可读前半按**编码后的字节**截（不截哈希）：深层路径或多字节字符能让一个目录名超过文件系统的
    # 单段上限（常见 255 字节），预览成功、提交却 `script_backup_failed`（Codex 评 #730 P2）
    encoded = readable.encode("utf-8")
    if len(encoded) > SLUG_READABLE_MAX_BYTES:
        readable = encoded[:SLUG_READABLE_MAX_BYTES].decode("utf-8", errors="ignore")
    return f"{readable}-{sha256(norm.encode('utf-8'))[:12]}"


#: 属主 / 属组 / 其他任一写位
_ANY_WRITE = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH


def resolve(root: str | os.PathLike, script: str) -> Path:
    """项目相对路径 → 要改的那个文件（真实路径）；不能安全地改就抛 `ScriptEditError`。"""
    root_real = Path(os.path.realpath(root))
    real = projectenv.contained_path(root, script)
    if real is None or not Path(real).is_file():
        raise ScriptEditError(
            ERROR_SCRIPT_NOT_FOUND, f"项目里没有这个脚本：{script}", script=script
        )
    real = Path(real)
    lexical = root_real.joinpath(*[p for p in script.replace("\\", "/").split("/") if p])
    # 脚本或它在项目内的任一父目录是符号链接：写穿过去改的是别处的文件，替换则把链接换成普通文件
    if os.path.normcase(str(lexical)) != os.path.normcase(str(real)) or lexical.is_symlink():
        raise ScriptEditError(
            ERROR_SCRIPT_IS_SYMLINK, f"脚本经过符号链接，不改：{script}", script=script
        )
    st = real.stat()
    if st.st_nlink > 1:  # `os.replace` 会断开另一个名字
        raise ScriptEditError(
            ERROR_SCRIPT_HARDLINKED, f"脚本有硬链接，不改：{script}", script=script
        )
    if not (os.access(real, os.W_OK) and os.access(real.parent, os.W_OK | os.X_OK)):
        raise ScriptEditError(ERROR_SCRIPT_READONLY, f"没有写权限：{script}", script=script)
    # 权限位本身也要看：以 root（或其它越过权限位的账号）运行时 `os.access` 一律说可写，用户明确
    # 设成只读的脚本（0444）/ 文件夹（0555）照样会被改（Codex 评 #730 P2）。任一 w 位都没有 = 只读
    if not (st.st_mode & _ANY_WRITE and real.parent.stat().st_mode & _ANY_WRITE):
        raise ScriptEditError(ERROR_SCRIPT_READONLY, f"设成了只读：{script}", script=script)
    try:
        if os.statvfs(real.parent).f_flag & getattr(os, "ST_RDONLY", 1):
            raise ScriptEditError(ERROR_SCRIPT_READONLY, f"只读卷：{script}", script=script)
    except (AttributeError, OSError):  # Windows 没有 statvfs；量不了就交给 access 那一判
        pass
    return real


_GIT_TIMEOUT_S = 3.0


def _kill_tree(proc: subprocess.Popen, job=None) -> None:
    """只杀自己起的 git 及其子孙：POSIX 用它自己的进程组；Windows 用 Job Object（`TerminateJobObject`）。

    Windows 不靠 `taskkill /T`：它顺父进程 PID 链找后代，venv 启动器 → 真解释器 → 孙进程这类链一断就漏；
    Job 成员关系由内核维护，与父子链无关。没有 Job（建不起来）才退到 `taskkill /T`。
    """
    try:
        if os.name == "nt":
            if job is not None:
                job.kill()
            else:
                subprocess.run(  # noqa: S603, S607 — 固定 argv，pid 是自己 Popen 出来的
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                    check=False,
                    creationflags=CREATE_NO_WINDOW,
                )
        else:
            import signal

            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def _run_git_bounded(args: list[str], timeout: float = _GIT_TIMEOUT_S) -> tuple[int, str] | None:
    """跑一条只读 git，**无论如何**在 ~timeout 内返回；超时 / 起不来 / 出错回 None。

    `subprocess.run(timeout=)` 超时后 kill 了直接子进程，却还会 `communicate()` 等管道读到 EOF——孙进程
    （credential helper / fsmonitor 守护 / 代理）握着管道不放就永远等下去（QA-WIN-25）。这里
    stdout/stderr 写到临时文件、stdin 给 DEVNULL，只 `wait(timeout)` 直接子进程，没有管道可等。
    """
    import tempfile

    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"  # status 不去刷新 index（不写、不抢锁）
    env["GIT_TERMINAL_PROMPT"] = "0"  # 任何凭据 / 确认提示直接失败，不等终端
    env["GIT_ASKPASS"] = ""
    env["GIT_PAGER"] = "cat"
    kwargs: dict = {}
    if os.name != "nt":
        kwargs["start_new_session"] = True  # 自成进程组，超时可整组杀
    try:
        with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
            proc = subprocess.Popen(  # noqa: S603, S607 — argv 是列表，shell=False
                ["git", "-c", "core.fsmonitor=false", *args],
                stdin=subprocess.DEVNULL,
                stdout=out_f,
                stderr=err_f,
                env=env,
                creationflags=CREATE_NO_WINDOW,  # GUI 拥有的子进程：Windows 上不闪控制台窗（非 Windows 恒为 0）
                **kwargs,
            )
            job = None
            if os.name == "nt":
                try:
                    from tavotto.engine import desktopproc

                    # 复用桌面进程所有者的 Job 封装（KILL_ON_JOB_CLOSE）；起进程到入 Job 之间的瞬间窗口与它相同
                    job = desktopproc._windows_job_for(proc)  # noqa: SLF001
                except Exception:  # noqa: BLE001 — 退到 taskkill /T
                    job = None
            try:
                try:
                    code = proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    _kill_tree(proc, job)
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        pass  # 杀不掉也不等：预览照常出
                    return None
            finally:
                if job is not None:
                    job.close()  # KILL_ON_JOB_CLOSE：正常退出后遗留的后台孙进程也一并收掉
            out_f.seek(0)
            return code, out_f.read().decode("utf-8", errors="replace")
    except (OSError, ValueError):
        return None


def git_state(path: Path) -> dict | None:
    """脚本受不受 git 管、有没有未提交的修改（只读探测，**有界**）；没有 git / 不在仓库里 / 超时回 None。"""
    res = _run_git_bounded(["-C", str(path.parent), "status", "--porcelain", "--", path.name])
    if res is None:
        return None
    returncode, stdout = res
    if returncode != 0:
        return None
    line = stdout.strip()
    if line.startswith("??"):
        return {"tracked": False, "dirty": True}
    return {"tracked": True, "dirty": bool(line)}


_CHECKSUM_NAMES = re.compile(r"^(CHECKSUMS.*|SHA\d*SUMS.*|MD5SUMS.*|.+\.(sha\d+|md5))$", re.I)


def checksum_manifests(path: Path) -> list[str]:
    """同目录里列着这个脚本的校验清单（改完校验值会变，ADR 0094 §7.1）。只看文件名与内容里有没有它。"""
    out: list[str] = []
    try:
        entries = sorted(path.parent.iterdir())
    except OSError:
        return out
    for entry in entries[:500]:
        if not _CHECKSUM_NAMES.match(entry.name) or not entry.is_file():
            continue
        try:
            if entry.stat().st_size > 1_000_000:
                continue
            if path.name in entry.read_text(encoding="utf-8", errors="replace"):
                out.append(entry.name)
        except OSError:
            continue
    return out


def _contained_backup_dir(store: Store, script: str, path: Path) -> Path:
    """项目里那份备份要写进的目录 `path`（`<project_dir>/<slug>` 或它下面的时间戳目录）：从项目根往下**每一级**
    都不许是符号链接（`lstat`）、实体都在项目根内（`projectenv.contained_path`，realpath 之后按前缀判）。
    `tavottofile/script-backups` 或 slug 目录被换成指向项目外的链接时，`mkdir` / 写文件会跟过去把
    `original.py` / `meta.json` 写到项目外（Codex 评 #730 P1）。不在项目里 / 不是目录 → `script_backup_unsafe`。"""
    root = Path(store.root)
    try:
        rel = path.relative_to(root)
    except ValueError:
        raise ScriptEditError(
            ERROR_BACKUP_UNSAFE, f"备份目录不在项目里：{path}", script=script
        ) from None
    cur = root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink() or (os.path.lexists(cur) and not cur.is_dir()):
            raise ScriptEditError(
                ERROR_BACKUP_UNSAFE, f"备份目录经过符号链接或不是文件夹：{cur}", script=script
            )
    if projectenv.contained_path(root, rel) is None:
        raise ScriptEditError(ERROR_BACKUP_UNSAFE, f"备份目录不在项目里：{path}", script=script)
    return path


def _new_dir(parent: Path, base: str) -> Path:
    """`<月日_时分秒>`，同一秒已占用接 `-2`、`-3`；`mkdir` 本身就是占有（与写回备份同一做法）。"""
    projectroot.mkdirs(parent)  # 项目根不在时不替用户建回来（B4）
    n = 1
    while True:
        cand = parent / (base if n == 1 else f"{base}-{n}")
        try:
            cand.mkdir()
            return cand
        except FileExistsError:
            n += 1


def _existing_ancestor(path: Path) -> Path:
    """`path` 自己或最近一级已经存在的上级（新建目录链从它下面开始）。"""
    while not path.exists() and path.parent != path:
        path = path.parent
    return path


def _fsync_parents(directory: Path, anchor: Path) -> None:
    """`directory` 的每一级上级直到 `anchor`（含）目录项落盘：新建的目录链整条挂进已存在的树。"""
    parent = directory.parent
    while True:
        atomicio.fsync_dir(parent)
        if parent == anchor or parent.parent == parent or anchor not in parent.parents:
            return
        parent = parent.parent


def _metas(parent: Path) -> list[tuple[Path, dict]]:
    out: list[tuple[Path, dict]] = []
    if not parent.is_dir():
        return out
    for d in parent.iterdir():
        try:
            meta = json.loads((d / META_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict) and (d / _original_name(str(meta.get("script", "")))).is_file():
            out.append((d, meta))
    out.sort(key=lambda it: (it[1].get("created", 0), it[0].name))
    return out


def _prune(parent: Path) -> None:
    """留 pristine 与最近 `KEEP_RECENT` 条；只删非 pristine 的。"""
    rest = [d for d, meta in _metas(parent) if not meta.get("pristine")]
    for d in rest[: max(0, len(rest) - KEEP_RECENT)]:
        shutil.rmtree(d, ignore_errors=False)


def replace(
    store: Store,
    script: str,
    new_bytes: bytes,
    *,
    kind: str,
    expect_before: str,
    meta: dict | None = None,
) -> dict:
    """备份（两处）→ 原子替换。返回这份备份的记录（含 `id`）。

    `expect_before` 是调用方预览时看到的磁盘 sha256：替换前再核一次，对不上 `script_changed_since_preview`
    （确认界面停留期间脚本被改过）。两处备份全部写完并 fsync 才碰原件；任何一步失败原件逐字节不变、
    这次建出来的备份目录删掉。

    整段（校验和 → 备份 → 替换）持这份脚本的 `scriptlock.script_guard`（可重入：提交 / 复原端点在外层
    已经拿着它做完 busy 复判）；替换只经 `scriptlock.write_script`。
    """
    path = resolve(store.root, script)
    with scriptlock.script_guard(path):
        return _replace_locked(
            store, script, path, new_bytes, kind=kind, expect_before=expect_before, meta=meta
        )


def backup_only(
    store: Store, script: str, data: bytes, *, kind: str, meta: dict | None = None
) -> dict:
    """把 `data` 备份两处（与 `replace` 同一套目录、同一套 fsync / 回滚），**不碰原件**：用来留一份「此刻的字节」或「起跑快照」，
    之后由用户点了才经 `replace(expect_before=…)` 还原。返回备份记录（含 `id`；`before` 是 `data` 的摘要）。"""
    path = resolve(store.root, script)
    with scriptlock.script_guard(path):
        return _replace_locked(
            store, script, path, data, kind=kind, expect_before="", meta=meta, backup_data=data
        )


def _replace_locked(
    store: Store,
    script: str,
    path: Path,
    new_bytes: bytes,
    *,
    kind: str,
    expect_before: str,
    meta: dict | None,
    backup_data: bytes | None = None,
) -> dict:
    """`backup_data` 给了 = 只备份它、不写原件（`backup_only`）；不给 = 备份磁盘上的原件再替换。"""
    old = path.read_bytes() if backup_data is None else backup_data
    if backup_data is None and sha256(old) != expect_before:
        raise ScriptEditError(
            ERROR_SCRIPT_CHANGED, "预览之后脚本被改过了，请重新预览", script=script
        )
    st = path.stat()
    slug = slug_of(script)
    pristine = not _metas(store.project_dir / slug) and not _metas(store.mirror_dir / slug)
    record = {
        "kind": kind,
        "script": script.replace("\\", "/"),
        "script_abs": str(path),
        "created": time.time(),
        "tavotto_version": __version__,
        "pristine": pristine,
        "before": {
            "sha256": sha256(old),
            "size": len(old),
            "mtime_ns": st.st_mtime_ns,
            "mode": stat.S_IMODE(st.st_mode),
        },
        "after": {"sha256": sha256(new_bytes), "size": len(new_bytes)},
        **(meta or {}),
    }
    created: list[Path] = []
    # 这次可能新建的目录链（`script-backups/`、`<slug>/`、时间戳目录）从哪一级开始是新的
    anchors = {
        "project": _existing_ancestor(store.project_dir / slug),
        "mirror": _existing_ancestor(store.mirror_dir / slug),
    }
    # 项目里那一份：建之前逐级核对（链接 / 出项目就拒），建完再核一次新建的时间戳目录（防中途被换成链接）
    _contained_backup_dir(store, script, store.project_dir / slug)
    try:
        pdir = _new_dir(store.project_dir / slug, time.strftime("%m%d_%H%M%S"))
        created.append(pdir)
        _contained_backup_dir(store, script, pdir)
        mdir = store.mirror_dir / slug / pdir.name
        mdir.mkdir(parents=True, exist_ok=False)
        created.append(mdir)
        record["id"] = f"{slug}/{pdir.name}"
        backup_name = _original_name(script)
        for d in (pdir, mdir):
            atomicio.write_bytes(d / backup_name, old)
            atomicio.write_json(d / META_NAME, record, indent=2)
        # 文件与时间戳目录自己落了盘不够：把它挂进备份树的那些目录项也要落盘，否则掉电后
        # 改后的脚本在、两份备份目录却可能都不在（Codex 评 #730 P2）
        for d, anchor in ((pdir, anchors["project"]), (mdir, anchors["mirror"])):
            _fsync_parents(d, anchor)
    except ScriptEditError:
        for d in created:
            shutil.rmtree(d, ignore_errors=True)  # 链接本身 rmtree 不跟过去（它拒绝符号链接）
        raise
    except (OSError, atomicio.AtomicWriteError) as exc:
        for d in created:
            shutil.rmtree(d, ignore_errors=True)
        raise ScriptEditError(
            ERROR_BACKUP_FAILED, f"备份写不进去，脚本没有被修改：{exc}", script=script
        ) from exc
    # 备份与确认之间的最后一次核对：竞争窗口只剩这一次读与 replace 之间
    if backup_data is None and sha256(path.read_bytes()) != expect_before:
        for d in created:
            shutil.rmtree(d, ignore_errors=True)
        raise ScriptEditError(
            ERROR_SCRIPT_CHANGED, "预览之后脚本被改过了，请重新预览", script=script
        )
    if backup_data is not None:
        record["durable"] = True
        for parent in (store.project_dir / slug, store.mirror_dir / slug):
            try:
                _prune(parent)
            except OSError:
                pass
        return record
    durable = True
    try:
        scriptlock.write_script(path, new_bytes, mode=stat.S_IMODE(st.st_mode))
    except atomicio.AtomicWriteError as exc:
        if exc.code != "dir_fsync_failed":
            raise ScriptEditError(
                ERROR_REPLACE_FAILED, f"替换失败，脚本没有被修改：{exc.message}", script=script
            ) from exc
        # `os.replace` 已经成功：脚本**已经**是改后的那份，只是目录项没确认落盘。不能报「没改」——调用方
        # 照常让会话失效、刷新界面，再提醒一句（Codex 评 #730 P2）
        durable = False
    record["durable"] = durable
    for parent in (store.project_dir / slug, store.mirror_dir / slug):
        try:
            _prune(parent)
        except OSError:  # 清理失败不影响这次改动；下次再清
            pass
    return record


def _state_of(meta: dict, current: str | None) -> str:
    if current == (meta.get("after") or {}).get("sha256"):
        return STATE_CURRENT
    if current == (meta.get("before") or {}).get("sha256"):
        return STATE_BEFORE
    return STATE_CHANGED


def _bound(meta: dict, slug: str, name: str) -> bool:
    """这份记录属于它所在的目录：`id` 就是 `<slug>/<目录名>`，`script` 的 slug 就是这个 slug。

    复原的写目标（`meta["script"]`）与撤销明细全从记录里来：记录被改成指着另一个脚本（手改、同步盘冲突、
    拷错目录）时，不绑定的话复原会把这份 `original.py` 写到**另一个**脚本上（Codex 评 #730 P2）。对不上的
    一律当不存在。"""
    script = meta.get("script")
    return (
        isinstance(script, str)
        and bool(script)
        and meta.get("id") == f"{slug}/{name}"
        and slug_of(script) == slug
    )


def history(
    store: Store,
    script: str | None = None,
    *,
    undoable: Callable[[bytes, dict], bool] | None = None,
) -> list[dict]:
    """备份记录（新的在前），每条多一个 `state`（相对磁盘此刻）。项目内那份不在就读镜像。

    `script` 为 None 时列整个项目的（设置里的「脚本改写备份」）。`undoable(此刻字节, 记录)` 由调用方给
    （`scriptedit.undoable`，与复原端点 `undo_edits` 同一个判据；本模块不认识改写明细）：只对「之后又被改过」
    的记录问，结果进 `undoable`——界面据此决定给不给「只撤销那几处」。
    """
    if script is None:
        slugs: set[str] = set()
        for base in (store.project_dir, store.mirror_dir):
            if base.is_dir():
                slugs.update(d.name for d in base.iterdir() if d.is_dir())
    else:
        slugs = {slug_of(script)}
    by_id: dict[str, dict] = {}
    for slug in slugs:
        for parent in (store.mirror_dir / slug, store.project_dir / slug):
            for d, meta in _metas(parent):
                if _bound(meta, slug, d.name):
                    by_id[meta["id"]] = meta
    current: dict[str, bytes | None] = {}
    out = []
    for meta in by_id.values():
        name = meta["script"]
        if name not in current:
            try:
                current[name] = resolve(store.root, name).read_bytes()
            except (ScriptEditError, OSError):
                current[name] = None
        data = current[name]
        now = None if data is None else sha256(data)
        state = _state_of(meta, now)
        # `current_sha256`：列表算 state 那一刻磁盘上的脚本。复原时原样带回（`expected_sha256`），后端
        # 在锁里核对——界面挂着的是旧状态时不许按它做整份覆盖（Codex 评 #730 P1）
        can_undo = (
            state == STATE_CHANGED
            and data is not None
            and undoable is not None
            and undoable(data, meta)
        )
        out.append(dict(meta, state=state, current_sha256=now, undoable=can_undo))
    out.sort(key=lambda m: m.get("created", 0), reverse=True)
    return out


def load(store: Store, backup_id: str) -> tuple[dict, bytes]:
    """一份备份的记录与原字节。`id` 形如 `<slug>/<时间戳>`；两段都只许是目录名（不许 `..`）。记录必须绑定在
    它所在的目录上（`_bound`：`id` 与请求的一致、`script` 的 slug 就是目录的 slug），原字节必须是记录里的
    改前哈希——否则当不存在，复原绝不按一份被改过的记录去写另一个脚本。"""
    parts = backup_id.split("/") if isinstance(backup_id, str) else []
    if len(parts) != 2 or any(not p or p in (".", "..") or "\\" in p for p in parts):
        raise ScriptEditError(ERROR_BACKUP_UNKNOWN, "没有这份备份", id=str(backup_id))
    for base in (store.project_dir, store.mirror_dir):
        d = base / parts[0] / parts[1]
        try:
            meta = json.loads((d / META_NAME).read_text(encoding="utf-8"))
            if not isinstance(meta, dict) or not _bound(meta, parts[0], parts[1]):
                continue
            data = (d / _original_name(meta["script"])).read_bytes()
        except (OSError, ValueError):
            continue
        if sha256(data) == (meta.get("before") or {}).get("sha256"):
            return meta, data
    raise ScriptEditError(ERROR_BACKUP_UNKNOWN, "没有这份备份", id=backup_id)
