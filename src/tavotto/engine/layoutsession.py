"""会话状态以后端为准（#715 PR-B）：「这个项目上次开着哪份排版」与「这个槽位属于哪个项目」。

为什么要放在后端：桌面壳每次启动 sidecar 都可能换端口，而 localStorage 按 origin（协议 + 主机 +
端口）隔离——换了端口就是一份全新的空存储，前端记在本机的「上次打开的排版」随之丢失，用户每次
启动都落在一份空白排版上（#715，Windows 实测 5 次启动 5 个 origin）。稳定端口（PR-A #718，ADR
0108 §一—§二）能让 origin 尽量不变，但端口被占时仍然会变；所以这类**丢了用户就找不回工作**的状态
以数据目录里的这份文件为准，前端的 localStorage 只当缓存（ADR 0108 §三）。

文件 `data_dir()/state/layout-sessions.json`，只由本模块读写：

```json
{
  "version": 1,
  "projects": {"<normalize_path_identity(项目路径)>": {"last": {"doc_id", "name", "at"}, "prev": {...}, "pending": {...}}},
  "no_project": {"last": {...}, "prev": {...}, "pending": {...}},
  "owners": {"<槽位 doc_id>": "<项目键>" | null},
  "owner_revisions": {"<槽位 doc_id>": "<该次提交归属时槽位正文的 revision>"}
}
```

* 键用 `config.normalize_path_identity(项目路径)`——与 `app._project_id()`、`pool._norm_dir()`
  同一份判断；短 id 是它的 sha1 前缀、反解不回路径，所以落盘存的是路径本身。
* `no_project` 是「没开项目」那一组（后端没有打开的项目时的排版）；`owners` 里值为 `null`
  表示「确认过：写它的时候没开项目」，与「没有这条记录（不知道）」是两档。
* **每组三个指针**（文档恢复可靠性修复，2026-10-11）：`last` 只指向**正文已经可恢复**的槽位
  （durable）；`prev` 是上一份 durable（容量 1）；`pending` 是最新的「想打开」意图但槽位还没有
  有效正文（容量 1，不替换 durable last）。正文落盘成功的那一次提交里 `commit_slot` 把匹配的
  pending 晋升为 last。
* `owner_revisions[doc]` = 记归属那一刻槽位正文的 revision。它与槽位当前 revision 不一致 =
  进程死在「正文已落盘、元数据未提交」之间（或正文被不认识这条记录的人改过）→ 该归属**待核对**，
  不当 `this` 也不当 `other`。没有这条（旧记录）按原样信任——兼容边界，不是保证。
* **不能放的位置**：`layouts/_autosave/`（槽位目录，清理按文件名扫）、`layouts/`（命名画布）、
  项目的 `tavottofile/`（随项目包、网盘流动，而这是本机的会话状态）。

纯标准库。写入一律 `atomicio`（ADR 0023）。

**读取结果有四档**（`_read()` 回 `(state, status)`），不再无差别当「空的」：

* `missing`：文件不存在，首次空状态；
* `ok`：读到了；单个字段坏（NaN、类型错）只丢那个字段，未知键原样保留，写回时带上；
* `recovered`：主文件的字节坏了，原字节已存成 `state/layout-sessions.corrupt-<ms>.json`
  （最多留 3 份），改用 `layout-sessions.json.bak`（每次成功写主文件后同 payload 再写的一份）；
* `degraded`：读不到可信的状态——① 读失败（没拿到字节）；② 字节坏且没有可用的 bak（已备份原字节，
  当空）；③ `version` 比本程序认识的新。①③ **拒绝一切写回**（`SessionStateUnavailable`）：
  拿空状态覆盖一份可能完整、或比我们新的文件，就是把一次读故障变成永久丢数据；②原字节已备份，写入放行。

并发：模块锁 `_LOCK` = 进程内线程锁 + 跨进程文件锁（`state/layout-sessions.lock`，POSIX `fcntl.flock`、
Windows `msvcrt.locking`，纯标准库），多个进程共用一个数据目录时读改写不丢更新；拿不到锁（5 s）
抛 `SessionStateUnavailable`。**失败即关门**：锁文件打不开 / 文件系统拒绝咨询锁（ENOLCK、EOPNOTSUPP…）
同样抛它，绝不退回只有进程内的锁（会静默丢更新）；每个进程只记一次日志。
**锁顺序全局固定：槽位的 `_document_lock`（app）→ 会话锁**。会话锁内不读任何正文、不调需要文档锁的函数；
要槽位 revision 的判据一律由调用方在锁外算好传进来。

导出默认值（`tavotto.export.defaults`，丢了会静默从 1200 ppi 退回 600 ppi，#715 证据）同理
迁到数据目录，按用户一份：`state/export-defaults.json`。内容由前端定义（`lib/exportDefaults.ts`
是它的语义唯一出处），这里只守「是个不大的 JSON 对象」。
"""

from __future__ import annotations

import copy
import errno
import hashlib
import json
import logging
import math
import os
import re
import threading
import time
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from pathlib import Path
from typing import Any, ContextManager, NamedTuple

from . import atomicio, config, documents

try:  # POSIX
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]
try:  # Windows
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]

LOG = logging.getLogger(__name__)

STATE_DIRNAME = "state"
FILENAME = "layout-sessions.json"
BACKUP_SUFFIX = ".bak"
CORRUPT_PREFIX = "layout-sessions.corrupt-"
MAX_CORRUPT_COPIES = 3
LOCK_FILENAME = "layout-sessions.lock"
LOCK_TIMEOUT_S = 5.0
EXPORT_DEFAULTS_FILENAME = "export-defaults.json"
FORMAT_VERSION = 1
OPEN_INTENTS_KEY = "document_open_intents"
OPEN_INTENTS_VERSION = 1
_MAX_INTENT_SEQUENCE = 2**53 - 1
_INTENT_ROW_KEYS = frozenset({"sequence", "latest", "witness"})
_INTENT_LATEST_KEYS = frozenset({"doc_id", "pointer"})
#: b30 分支旧构建写过的 latest 形状（多一个格式轴）。读时归一，写回只落新形状。
_LEGACY_INTENT_LATEST_KEYS = frozenset({"document_format", "doc_id", "pointer"})
#: 旧构建把项目文件关联分成 legacy / v4 两层时可能出现的键。
_LEGACY_FORMAT_KEYS = frozenset({"legacy", "v4"})
PROJECT_FILES_KEY = "document_project_files"
_PROJECT_FILE_ROW_KEYS = frozenset(
    {
        "intent_sequence",
        "working_revision",
        "axis",
        "axis_known",
        "target",
        "pending",
    }
)
_PROJECT_FILE_TICKET_KEYS = frozenset(
    {
        "sequence",
        "binding_sequence",
        "name",
        "file",
        "autosave_revision",
        "axis",
    }
)
_PROJECT_FILE_TARGET_KEYS = frozenset({"sequence", "name", "file", "revision", "synced_axis"})

#: 读取结果四档（`_read()` 的第二项、`GET /api/layout-session` 的 `index`）
STATUS_OK = "ok"
STATUS_MISSING = "missing"
STATUS_DEGRADED = "degraded"
STATUS_RECOVERED = "recovered"

#: 前端 documentId 的形状：`newId('d')` 出来的都在这个字符集里。与 `app._autosave_path`
#: 的净化同一个字符集——owners 的键就是槽位文件名去掉 `.json`。
_DOC_ID_RE = re.compile(r"^[\w\-]{1,128}$")
#: 排版名是用户内容，只用来在「找不到上次排版」那句话里指名；截一个上限防止粘错。
MAX_NAME_CHARS = 500
#: 导出默认值的序列化上限（字节）。现在的形状不到 200 字节。
MAX_EXPORT_DEFAULTS_BYTES = 16 * 1024

#: 每组里本模块认识的指针；组内其余键原样保留
POINTERS = ("last", "prev", "pending")
_TOP_KNOWN = frozenset({"version", "projects", "no_project", "owners", "owner_revisions"})
_MAX_SCRUB_DEPTH = 32
_MAX_REVISION_CHARS = 128

#: `commit_slot` 的 key：这次保存的 pj 已失效，归属是「不知道」——不记、不晋升
UNKNOWN: Any = object()

_PREFS_LOCK = threading.Lock()


class SessionStateUnavailable(OSError):
    """会话状态此刻不能安全写（读不到可信的状态 / 未来格式 / 跨进程锁拿不到）。

    是 `OSError`：调用方对「元数据写不进去」本来就按 `except OSError` 处理，正文照旧保存。
    """


# ------------------------------- 锁 -----------------------------------------


def _canonical_state_dir() -> Path:
    """锁文件所在目录：**数据目录的 realpath**。两个进程用不同写法（符号链接别名、大小写、相对路径）
    指向同一个数据目录时，必须打开同一个锁文件，否则互不排斥。"""
    return config.data_dir().resolve() / STATE_DIRNAME


def canonical_state_dir() -> Path:
    """`state/` 的规范位置（数据目录 realpath 下）：各种跨进程锁文件都放这里。"""
    return _canonical_state_dir()


def lock_path() -> Path:
    return _canonical_state_dir() / LOCK_FILENAME


def doclock_path(stripe: int) -> Path:
    """槽位文档锁条带 `stripe` 的锁文件（`app._document_lock`）；与 `lock_path` 同一个规范目录。"""
    return _canonical_state_dir() / "doclocks" / f"{stripe}.lock"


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


class _StateLock:
    """线程锁 + 跨进程文件锁的组合上下文。不可重入（持锁期间别再进来）。"""

    def __init__(self) -> None:
        self._thread = threading.Lock()
        self._fd: int | None = None

    def __enter__(self) -> _StateLock:
        deadline = time.monotonic() + LOCK_TIMEOUT_S
        if not self._thread.acquire(timeout=LOCK_TIMEOUT_S):
            raise SessionStateUnavailable("会话状态被本进程的另一个请求占着超过 5 秒")
        try:
            self._fd = acquire_file_lock(lock_path(), deadline)
        except BaseException:
            self._thread.release()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        fd, self._fd = self._fd, None
        try:
            if fd is not None:
                release_file_lock(fd)
        finally:
            self._thread.release()


_LOCK = _StateLock()


def state_path() -> Path:
    """会话状态文件在哪。**唯一出处**。"""
    return config.data_path(STATE_DIRNAME, FILENAME)


def backup_path() -> Path:
    return state_path().with_name(FILENAME + BACKUP_SUFFIX)


def export_defaults_path() -> Path:
    return config.data_path(STATE_DIRNAME, EXPORT_DEFAULTS_FILENAME)


def project_key(path: str | Path) -> str:
    """项目在这份文件里的键。"""
    return config.normalize_path_identity(path)


def valid_doc_id(doc_id: object) -> bool:
    return isinstance(doc_id, str) and bool(_DOC_ID_RE.match(doc_id))


# ------------------------------- 读 / 写 ------------------------------------

_DROP = object()


def _scrub(value: Any, depth: int = 0) -> Any:
    """未知键里的内容原样保留，但非有限数（写出去会让整份写盘失败）整个丢掉。"""
    if depth > _MAX_SCRUB_DEPTH:
        return _DROP
    if isinstance(value, float):
        return value if math.isfinite(value) else _DROP
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            cleaned = _scrub(v, depth + 1)
            if cleaned is not _DROP:
                out[k] = cleaned
        return out
    if isinstance(value, list):
        return [c for c in (_scrub(v, depth + 1) for v in value) if c is not _DROP]
    return value


def _clean_last(raw: object) -> dict | None:
    if not isinstance(raw, dict) or not valid_doc_id(raw.get("doc_id")):
        return None
    name = raw.get("name")
    at = raw.get("at")
    return {
        "doc_id": raw["doc_id"],
        "name": name[:MAX_NAME_CHARS] if isinstance(name, str) else "",
        # 非有限数（`1e400` 解析成 inf、`NaN`）按坏值处理：int(inf) 会抛 OverflowError，让每一次读写都
        # 失败（#719 Codex P2）；只丢这一个字段，不让整份状态作废
        "at": int(at)
        if isinstance(at, (int, float)) and not isinstance(at, bool) and math.isfinite(at)
        else 0,
    }


def _clean_group(raw: object) -> dict:
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for name in POINTERS:
        entry = _clean_last(raw.get(name))
        if entry is not None:
            out[name] = entry
    # `prev` 是另一份 durable 排版；旧索引或交错请求留下重复指针时，
    # 不能把同一份正文作为两条恢复候选。保留 last 这个最新意图。
    if out.get("last") and out.get("prev") and out["last"]["doc_id"] == out["prev"]["doc_id"]:
        del out["prev"]
    for k, v in raw.items():
        if isinstance(k, str) and k not in POINTERS:
            cleaned = _scrub(v)
            if cleaned is not _DROP:
                out[k] = cleaned
    return out


def _empty() -> dict:
    return {"projects": {}, "no_project": {}, "owners": {}, "owner_revisions": {}, "_extra": {}}


def _row_sequence(row: object) -> int:
    value = row.get("intent_sequence") if isinstance(row, dict) else None
    return value if type(value) is int else -1


def _looks_like_project_file_row(value: object) -> bool:
    return isinstance(value, dict) and set(value) == _PROJECT_FILE_ROW_KEYS


def _normalize_legacy_metadata(extra: dict) -> None:
    """把 b30 分支旧构建写过的元数据块归一成当前形状（只改内存，写回自然落新形状）。

    旧构建给打开意图的 `latest` 多带一个 `document_format`，并把项目文件关联按
    `legacy` / `v4` 分成两层。单一存储后这两个轴都不存在；不认它们会让整份
    state 被判 `invalid_open_intent` / `invalid_project_file` → 只读（`set_last` /
    `commit_*` / `delete_slot` 全部 `SessionStateUnavailable`，只能手删 state 文件）。
    released main 从没写过这两个块，所以这里只服务跑过该分支旧构建的数据目录。

    归一判据保持窄：`latest` 必须**恰好**是旧闭集才动它；项目文件只有在
    `projects[key]` 的键全在 `{legacy, v4}` 且值不是整行时才当两层映射摊平。
    摊平后同一 docId 取 `intent_sequence` 大的，相同则 v4（更晚的语义）优先。
    """
    intents = extra.get(OPEN_INTENTS_KEY)
    if isinstance(intents, dict):
        rows: list[object] = []
        projects = intents.get("projects")
        if isinstance(projects, dict):
            rows.extend(projects.values())
        if intents.get("no_project") is not None:
            rows.append(intents["no_project"])
        for row in rows:
            latest = row.get("latest") if isinstance(row, dict) else None
            if isinstance(latest, dict) and set(latest) == _LEGACY_INTENT_LATEST_KEYS:
                latest.pop("document_format", None)

    files = extra.get(PROJECT_FILES_KEY)
    projects = files.get("projects") if isinstance(files, dict) else None
    if not isinstance(projects, dict):
        return
    for key, records in list(projects.items()):
        if not isinstance(records, dict) or not records:
            continue
        if not set(records) <= _LEGACY_FORMAT_KEYS:
            continue
        if any(_looks_like_project_file_row(value) for value in records.values()):
            # 值长得像一整行：这是新的扁平映射（docId 恰好叫 legacy / v4 的边界）。
            continue
        merged: dict = {}
        for fmt in ("legacy", "v4"):  # v4 后写：同序号时它留下
            layer = records.get(fmt)
            if not isinstance(layer, dict):
                continue
            for doc_id, row in layer.items():
                if not isinstance(row, dict):
                    merged.setdefault(doc_id, row)  # 坏值留给严格判据如实报错
                    continue
                previous = merged.get(doc_id)
                if previous is None or _row_sequence(row) >= _row_sequence(previous):
                    merged[doc_id] = row
        projects[key] = merged


def _parse_state(data: dict) -> dict:
    """顶层是对象时逐字段清洗；坏字段丢，其余（含未知键）保留。"""
    out = _empty()
    projects = data.get("projects")
    if isinstance(projects, dict):
        for key, group in projects.items():
            if not isinstance(key, str) or not key or not isinstance(group, dict):
                continue
            cleaned = _clean_group(group)
            if cleaned:
                out["projects"][key] = cleaned
    out["no_project"] = _clean_group(data.get("no_project"))
    owners = data.get("owners")
    if isinstance(owners, dict):
        out["owners"] = {
            k: v
            for k, v in owners.items()
            if valid_doc_id(k) and (v is None or (isinstance(v, str) and v))
        }
    revisions = data.get("owner_revisions")
    if isinstance(revisions, dict):
        out["owner_revisions"] = {
            k: v
            for k, v in revisions.items()
            if valid_doc_id(k) and isinstance(v, str) and 0 < len(v) <= _MAX_REVISION_CHARS
        }
    for k, v in data.items():
        if isinstance(k, str) and k not in _TOP_KNOWN:
            cleaned = _scrub(v)
            if cleaned is not _DROP:
                out["_extra"][k] = cleaned
    if out["_extra"]:
        # b30 分支旧构建的格式轴在单一存储里不存在：读时归一，别把只读判决留给
        # 一份本来完好的状态。写回走 `_payload`，落盘时已是新形状。
        _normalize_legacy_metadata(out["_extra"])
    return out


def _is_future(data: dict) -> bool:
    version = data.get("version")
    return isinstance(version, int) and not isinstance(version, bool) and version > FORMAT_VERSION


def _parse_bytes(raw: bytes) -> dict | None:
    """字节 → 顶层对象；不是 JSON / 顶层不是对象回 `None`。**接受 NaN**（逐字段清洗，不整份作废）。"""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _preserve_corrupt(raw: bytes, label: str = "primary", fresh: set[str] | None = None) -> bool:
    """把读不懂的原字节存成 `state/layout-sessions.corrupt-<ms>-<sha256 前 12 位>-<label>.json`。

    **按内容命名**：主文件与 bak 同一毫秒里先后损坏、字节不同时不会撞同一个文件名互相替换（旧的
    `corrupt-<ms>.json` 会，第二份原子替换掉第一份、两边都报成功，原字节永远丢了）。同样的字节只存一份
    （目录里已有内容相同的副本就算已保存）；**写完读回核对字节相等才报成功**，存不下 / 读回对不上回 False——
    调用方据此拒写。最多留 `MAX_CORRUPT_COPIES` 份，裁最旧的，但**本次加载里存下 / 命中的（`fresh`）一份都不裁**。
    """
    fresh = fresh if fresh is not None else set()
    directory = state_path().parent
    digest = hashlib.sha256(raw).hexdigest()[:12]
    try:
        for p in directory.glob(CORRUPT_PREFIX + "*.json"):
            if digest in p.name and p.is_file() and not p.is_symlink():
                try:
                    if p.read_bytes() == raw:
                        fresh.add(p.name)
                        return True
                except OSError:
                    continue
        target = directory / f"{CORRUPT_PREFIX}{int(time.time() * 1000)}-{digest}-{label}.json"
        atomicio.write_bytes(target, raw)
        if target.read_bytes() != raw:
            LOG.warning("会话状态的损坏副本读回对不上，不算保存成功")
            return False
        fresh.add(target.name)
        existing = sorted(directory.glob(CORRUPT_PREFIX + "*.json"))
        for stale in existing[:-MAX_CORRUPT_COPIES]:
            if stale.name in fresh:
                continue
            try:
                stale.unlink()
            except OSError:
                pass
        return True
    except OSError as exc:
        LOG.warning("会话状态的损坏副本存不下（%s）", exc)
        return False


class _Loaded(NamedTuple):
    state: dict
    status: str


def _load(*, preserve: bool = True) -> _Loaded:
    """读整份状态。`preserve=False` 时不写任何东西（候选发现、诊断）。

    不能安全写回的情形在 `state["_readonly"]` 里记原因，`_write` 据此拒写。
    """
    path = state_path()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        # 主文件不在：通常是首次。但 bak 若来自更新的 Tavotto / 读不动，它可能是唯一一份完整状态——
        # 不能当首次空去覆盖它（只读）。一份好的 v1 bak 不在这里翻案：主文件被删就是想重来
        bak_state, bak_readonly = _load_backup(preserve)
        if bak_readonly is None and bak_state is not None:
            # 顶层仍是 v1，但备份里的元数据块（打开意图 / 项目文件关联）可能来自
            # 更新的语义；未知版本不能让这次加载把它整份覆盖掉。
            bak_readonly = _metadata_reason(bak_state)
        if bak_readonly is None:
            return _Loaded(_empty(), STATUS_MISSING)
        return _from_backup(bak_state, bak_readonly, preserved=True)
    except OSError as exc:
        LOG.warning("会话状态读不动，本次拒绝写回（%s）", exc)
        state = _empty()
        state["_readonly"] = "unreadable"
        return _Loaded(state, STATUS_DEGRADED)
    data = _parse_bytes(raw)
    if data is not None:
        state = _parse_state(data)
        if _is_future(data):
            LOG.warning("会话状态来自更新的 Tavotto（version %s），只读不写", data.get("version"))
            state["_readonly"] = "future_version"
            return _Loaded(state, STATUS_DEGRADED)
        reason = _metadata_reason(state)
        if reason:
            state["_readonly"] = reason
            return _Loaded(state, STATUS_DEGRADED)
        return _Loaded(state, STATUS_OK)
    # 字节坏：先留原字节，再看 bak
    LOG.warning("会话状态文件损坏")
    fresh: set[str] = set()  # 本次加载存下的副本：同一次加载里的第二份不许把第一份裁掉
    preserved = _preserve_corrupt(raw, "primary", fresh) if preserve else True
    bak_state, bak_readonly = _load_backup(preserve, fresh)
    return _from_backup(bak_state, bak_readonly, preserved=preserved)


def _load_backup(preserve: bool, fresh: set[str] | None = None) -> tuple[dict | None, str | None]:
    """读 `.bak`，回 `(状态或 None, 只读原因或 None)`。

    * 不存在 → `(None, None)`；
    * 读不动（存在却读失败）→ `(None, "backup_unreadable")`——它可能是唯一完整的状态，不能当没有；
    * 字节坏 → 先留原字节（留不下 → `backup_corrupt_not_preserved`），`(None, 该原因或 None)`；
    * **未来版本** → 尽力解析，但只读 `future_version`：绝不用 v1 的空状态覆盖更新版本留下的备份；
    * 好的 → `(状态, None)`。"""
    try:
        raw = backup_path().read_bytes()
    except FileNotFoundError:
        return None, None
    except OSError as exc:
        LOG.warning("会话状态备份读不动，本次拒绝写回（%s）", exc)
        return None, "backup_unreadable"
    data = _parse_bytes(raw)
    if data is None:
        if preserve and not _preserve_corrupt(raw, "bak", fresh):
            return None, "backup_corrupt_not_preserved"
        return None, None
    if _is_future(data):
        LOG.warning("会话状态备份来自更新的 Tavotto（version %s），只读不写", data.get("version"))
        return _parse_state(data), "future_version"
    state = _parse_state(data)
    reason = _metadata_reason(state)
    return state, reason


def _from_backup(bak_state: dict | None, bak_readonly: str | None, *, preserved: bool) -> _Loaded:
    if bak_state is not None and bak_readonly is None:
        state, status = bak_state, STATUS_RECOVERED
    elif bak_state is not None:
        state, status = bak_state, STATUS_DEGRADED
    else:
        state, status = _empty(), STATUS_DEGRADED
    if bak_readonly:
        state["_readonly"] = bak_readonly
    elif not preserved:
        # 原字节没能留下副本：下一次写入会把它整份替换掉，那就是唯一一份字节的丢失。
        # 关门直到某次读取真的把它保存下来（保存成功后这一条自然消失）
        state["_readonly"] = "corrupt_not_preserved"
    return _Loaded(state, status)


def _read() -> tuple[dict, str]:
    """读整份状态，回 `(state, status)`，status 见模块文档的四档。"""
    loaded = _load()
    _remember_intent_witnesses(loaded.state)
    return loaded.state, loaded.status


def _payload(state: dict) -> dict:
    return {
        **dict(sorted(state.get("_extra", {}).items())),
        "version": FORMAT_VERSION,
        "projects": dict(sorted(state["projects"].items())),
        "no_project": state["no_project"],
        "owners": dict(sorted(state["owners"].items())),
        "owner_revisions": dict(sorted(state["owner_revisions"].items())),
    }


def _intent_data(state: dict) -> tuple[Any, str | None]:
    """新块严格闭集；旧程序保留未知块，新程序不能把未来语义整写掉。"""
    data = state.get("_extra", {}).get(OPEN_INTENTS_KEY, _DROP)
    if data is _DROP:
        return data, None
    if not isinstance(data, dict) or set(data) != {"version", "projects", "no_project"}:
        return data, "invalid_open_intents"
    if type(data["version"]) is not int or data["version"] != OPEN_INTENTS_VERSION:
        return data, "unknown_open_intents_version"
    projects = data["projects"]
    if not isinstance(projects, dict) or any(not isinstance(k, str) or not k for k in projects):
        return data, "invalid_open_intents"
    rows = list(projects.values())
    if data["no_project"] is not None:
        rows.append(data["no_project"])
    for row in rows:
        if not isinstance(row, dict) or set(row) != _INTENT_ROW_KEYS:
            return data, "invalid_open_intent"
        seq = row["sequence"]
        witness = row["witness"]
        if type(seq) is not int or not 1 <= seq <= _MAX_INTENT_SEQUENCE:
            return data, "invalid_open_intent"
        if not isinstance(witness, str) or re.fullmatch(r"[0-9a-f]{64}", witness) is None:
            return data, "invalid_open_intent"
        latest = row["latest"]
        if latest is not None and (
            not isinstance(latest, dict)
            or set(latest) != _INTENT_LATEST_KEYS
            or not valid_doc_id(latest["doc_id"])
            or latest["pointer"] not in ("last", "pending")
        ):
            return data, "invalid_open_intent"
    return data, None


def _intent_group(state: dict, key: str | None) -> dict | None:
    """这一组（项目 / 没开项目）的指针；意图元数据块读不懂时回 `None`——不要假装它是空的。"""
    _data, reason = _intent_data(state)
    if reason:
        return None
    return _group_view(state, key)


def _intent_digest(value: dict) -> str:
    return hashlib.sha256(atomicio.dumps_json(value)).hexdigest()


def _intent_witness(group: dict) -> str:
    return _intent_digest({pointer: group.get(pointer) for pointer in ("last", "pending")})


def _intent_row(data: Any, key: str | None) -> dict | None:
    if data is _DROP:
        return None
    return data["no_project"] if key is None else data["projects"].get(key)


def _intent_target_matches(group: dict, latest: dict | None) -> bool:
    if latest is None:
        return True
    target = group.get(latest["pointer"])
    return target is not None and target["doc_id"] == latest["doc_id"]


def _intent_view(state: dict, key: str | None) -> dict:
    base = {"version": OPEN_INTENTS_VERSION}
    data, reason = _intent_data(state)
    group = _intent_group(state, key)
    if state.get("_readonly") or reason or group is None:
        return {**base, "status": "unavailable"}
    witness = _intent_witness(group)
    row = _intent_row(data, key)
    # Rebuild the small closed record in fixed key order, independently of input JSON order.
    canonical = None
    if row:
        latest = row["latest"]
        canonical = {
            "sequence": row["sequence"],
            "latest": {k: latest[k] for k in ("doc_id", "pointer")} if latest is not None else None,
            "witness": row["witness"],
        }
    snapshot = _intent_digest({"current_witness": witness, "record": canonical})
    if row is None:
        return {**base, "status": "untracked", "snapshot": snapshot}
    if row["witness"] != witness or not _intent_target_matches(group, row["latest"]):
        return {**base, "status": "stale", "snapshot": snapshot}
    return {
        **base,
        "status": "ok",
        "sequence": row["sequence"],
        "snapshot": snapshot,
        "latest": canonical["latest"],
    }


def _remember_intent_witnesses(state: dict) -> None:
    data, reason = _intent_data(state)
    if data is _DROP or reason:
        return
    baseline = {}
    for key in [*data["projects"], None]:
        row = _intent_row(data, key)
        if row is None:
            continue
        group = _intent_group(state, key)
        baseline[key] = (
            not state.get("_readonly")
            and group is not None
            and row["witness"] == _intent_witness(group)
            and _intent_target_matches(group, row["latest"])
        )
    state["_intent_baseline"] = baseline


def _record_open_intent(state: dict, key: str | None, doc_id: str, pointer: str) -> bool:
    data, reason = _intent_data(state)
    group = _intent_group(state, key)
    if reason or group is None:
        raise SessionStateUnavailable(reason or "打开意图元数据块读不懂，不能建立打开意图")
    row = _intent_row(data, key)
    witness = _intent_witness(group)
    if (
        row is not None
        and row["latest"] == {"doc_id": doc_id, "pointer": pointer}
        and row["witness"] == witness
    ):
        # 同值不重写：同一个意图、同样的指针，写盘只会在时间线上多一次空转。
        return False
    seq = (row["sequence"] if row else 0) + 1
    if seq > _MAX_INTENT_SEQUENCE:
        raise SessionStateUnavailable("打开意图序号已耗尽，拒绝覆盖")
    if data is _DROP:
        data = {"version": OPEN_INTENTS_VERSION, "projects": {}, "no_project": None}
        state["_extra"][OPEN_INTENTS_KEY] = data
    row = {
        "sequence": seq,
        "latest": {"doc_id": doc_id, "pointer": pointer},
        "witness": witness,
    }
    if key is None:
        data["no_project"] = row
    else:
        data["projects"][key] = row
    state.setdefault("_intent_baseline", {})[key] = True
    return True


def _sync_intent_witnesses(state: dict) -> None:
    """只确认本次读取时可信的意图；旧程序留下的 stale 不能被普通保存洗白。"""
    data, reason = _intent_data(state)
    if reason:
        raise SessionStateUnavailable(reason)
    if data is _DROP:
        return
    for key, trusted in state.get("_intent_baseline", {}).items():
        if not trusted:
            continue
        group = _intent_group(state, key)
        if group is None:
            raise SessionStateUnavailable("打开意图元数据块读不懂，不能确认打开意图")
        row = _intent_row(data, key)
        latest = row["latest"]
        if latest is not None and not _intent_target_matches(group, latest):
            last = group.get("last")
            if latest["pointer"] == "pending" and last and last["doc_id"] == latest["doc_id"]:
                row["latest"] = {**latest, "pointer": "last"}
            else:
                row["latest"] = None
        row["witness"] = _intent_witness(group)


def _write(state: dict) -> None:
    reason = state.get("_readonly")
    if reason:
        raise SessionStateUnavailable(f"会话状态此刻不能安全写回（{reason}）")
    reason = _metadata_reason(state)
    if reason:
        raise SessionStateUnavailable(reason)
    _sync_intent_witnesses(state)
    payload = _payload(state)
    # Lock-free recovery reads can briefly block atomic replacement on Windows.
    # The session lock keeps this payload current across attempts.
    atomicio.retry_windows_replace(lambda: atomicio.write_json(state_path(), payload, indent=1))
    # 同 payload 再留一份：主文件日后坏了，这是上一份好状态。bak 写不出来不影响这次提交
    try:
        atomicio.retry_windows_replace(
            lambda: atomicio.write_json(backup_path(), payload, indent=1)
        )
    except OSError as exc:
        LOG.warning("会话状态备份写不出来（%s）", exc)


def _group(state: dict, key: str | None) -> dict:
    if key is None:
        return state["no_project"]
    return state["projects"].setdefault(key, {})


def _group_view(state: dict, key: str | None) -> dict:
    """只读地取一组；没有就回一个临时空组（不往 state 里建）。"""
    return state["no_project"] if key is None else state["projects"].get(key, {})


def _public(state: dict) -> dict:
    return {k: v for k, v in state.items() if not k.startswith("_")}


def _revision_value(value: object) -> bool:
    return (
        value is None or isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None
    )


def _axis_value(value: object) -> bool:
    return value is None or (
        isinstance(value, dict)
        and set(value) == {"editor_id", "sequence"}
        and valid_doc_id(value["editor_id"])
        and type(value["sequence"]) is int
        and 1 <= value["sequence"] <= _MAX_INTENT_SEQUENCE
    )


def _positive_sequence(value: object) -> bool:
    return type(value) is int and 1 <= value <= _MAX_INTENT_SEQUENCE


def _target_names(value: dict) -> bool:
    # app 是规范名/相对落点的唯一权威；这里只核 wire 形状，不拼路径、不探测文件。
    return all(isinstance(value.get(k), str) and bool(value[k]) for k in ("name", "file"))


def _ticket_value(value: object) -> bool:
    return (
        isinstance(value, dict)
        and set(value) == _PROJECT_FILE_TICKET_KEYS
        and _positive_sequence(value["sequence"])
        and type(value["binding_sequence"]) is int
        and 0 <= value["binding_sequence"] <= _MAX_INTENT_SEQUENCE
        and _target_names(value)
        and _revision_value(value["autosave_revision"])
        and _axis_value(value["axis"])
    )


def _project_files_data(state: dict) -> tuple[Any, str | None]:
    data = state.get("_extra", {}).get(PROJECT_FILES_KEY, _DROP)
    if data is _DROP:
        return data, None
    if not isinstance(data, dict) or set(data) != {"version", "projects"}:
        return data, "invalid_project_files"
    if type(data["version"]) is not int or data["version"] != 1:
        return data, "unknown_project_files_version"
    if not isinstance(data["projects"], dict):
        return data, "invalid_project_files"
    for key, records in data["projects"].items():
        if not isinstance(key, str) or not key or not isinstance(records, dict):
            return data, "invalid_project_files"
        for doc_id, row in records.items():
            if (
                not valid_doc_id(doc_id)
                or not isinstance(row, dict)
                or set(row) != _PROJECT_FILE_ROW_KEYS
            ):
                return data, "invalid_project_file"
            if (
                type(row["intent_sequence"]) is not int
                or not 0 <= row["intent_sequence"] <= _MAX_INTENT_SEQUENCE
                or not _revision_value(row["working_revision"])
                or not _axis_value(row["axis"])
                or type(row["axis_known"]) is not bool
            ):
                return data, "invalid_project_file"
            target, pending = row["target"], row["pending"]
            if target is not None and (
                not isinstance(target, dict)
                or set(target) != _PROJECT_FILE_TARGET_KEYS
                or not _positive_sequence(target["sequence"])
                or target["sequence"] > row["intent_sequence"]
                or not _target_names(target)
                or not _revision_value(target["revision"])
                or not _axis_value(target["synced_axis"])
            ):
                return data, "invalid_project_file"
            if pending is not None and (
                not _ticket_value(pending)
                or pending["sequence"] != row["intent_sequence"]
                or pending["binding_sequence"] != (target["sequence"] if target else 0)
            ):
                return data, "invalid_project_file"
    return data, None


def _metadata_reason(state: dict) -> str | None:
    _data, reason = _intent_data(state)
    if reason:
        return reason
    _data, reason = _project_files_data(state)
    return reason


def _project_file_address(key: object, doc_id: object) -> None:
    if not isinstance(key, str) or not key or not valid_doc_id(doc_id):
        raise ValueError("项目文件关联需要明确项目和工作文档 id")


def _project_file_row(state: dict, key: str, doc_id: str, *, create: bool = False) -> dict | None:
    data, reason = _project_files_data(state)
    if state.get("_readonly") or reason:
        raise SessionStateUnavailable(state.get("_readonly") or reason)
    if data is _DROP:
        if not create:
            return None
        data = {"version": 1, "projects": {}}
        state["_extra"][PROJECT_FILES_KEY] = data
    records = data["projects"].get(key, {})
    if doc_id not in records and create:
        records = data["projects"].setdefault(key, {})
        revision = state["owner_revisions"].get(doc_id)
        records[doc_id] = {
            "intent_sequence": 0,
            "working_revision": revision,
            "axis": None,
            "axis_known": revision is None,
            "target": None,
            "pending": None,
        }
    return records.get(doc_id)


def _project_file_view(state: dict, key: str, doc_id: str) -> dict:
    row = _project_file_row(state, key, doc_id)
    revision = state["owner_revisions"].get(doc_id) if row is None else row["working_revision"]
    target = row["target"] if row else None
    known = (
        (
            row["axis_known"]
            and row["working_revision"] == state["owner_revisions"].get(doc_id)
            and not owner_conflict(state, doc_id, key)
        )
        if row
        else revision is None
    )
    result = {
        "version": 1,
        "status": "ok",
        "binding": None,
        "edit": {
            "autosave_revision": revision,
            "axis": copy.deepcopy(row["axis"]) if row else None,
            "known": known,
        },
        "intent_sequence": row["intent_sequence"] if row else 0,
    }
    if target is not None:
        result["binding"] = {k: target[k] for k in ("sequence", "name", "file", "revision")}
        result["binding"]["dirty"] = not known or row["axis"] != target["synced_axis"]
    return result


def _actual_project_file_view(
    state: dict, key: str, doc_id: str, actual_autosave_revision: object = _DROP
) -> dict:
    result = _project_file_view(state, key, doc_id)
    if (
        actual_autosave_revision is not _DROP
        and actual_autosave_revision != result["edit"]["autosave_revision"]
    ):
        result["edit"]["known"] = False
        if result["binding"] is not None:
            result["binding"]["dirty"] = True
    return result


def read_project_file(key: str, doc_id: str, *, actual_autosave_revision: object = _DROP) -> dict:
    """只读当前项目/格式/工作副本的关联；不观察命名文件、不更新基线。"""
    _project_file_address(key, doc_id)
    if actual_autosave_revision is not _DROP and not _revision_value(actual_autosave_revision):
        raise ValueError("无效的自动保存正文证据")
    with _LOCK:
        state, status = _read()
        if status == STATUS_DEGRADED:
            return {"version": 1, "status": "unavailable"}
        return _actual_project_file_view(state, key, doc_id, actual_autosave_revision)


def _project_file_json(value: object) -> str:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError("无效的项目文件恢复证据") from exc


def validate_project_file_edit(
    edit: object, actual_base_revision: object, *, recovery: object = _DROP
) -> None:
    """用户编辑输入的唯一纯形状校验；无项目的保正文入口也消费本函数。"""
    if (
        not isinstance(edit, dict)
        or set(edit) != {"axis", "base_axis", "base_revision"}
        or not _axis_value(edit["axis"])
        or not _axis_value(edit["base_axis"])
        or not _revision_value(edit["base_revision"])
        or not _revision_value(actual_base_revision)
    ):
        raise ValueError("无效的项目文件用户编辑轴")
    if recovery is not _DROP:
        if (
            not isinstance(recovery, dict)
            or set(recovery) != {"revision", "expected"}
            or not _revision_value(recovery["revision"])
            or not isinstance(recovery["expected"], dict)
        ):
            raise ValueError("无效的项目文件恢复证据")
        _project_file_json(recovery["expected"])


def _prepare_project_file_edit(
    state: dict,
    doc_id: str,
    key: str,
    edit: dict,
    actual_base_revision: str | None,
    *,
    recovery: object = _DROP,
) -> str:
    row = _project_file_row(state, key, doc_id)
    if edit["base_revision"] != actual_base_revision:
        return "superseded"
    if recovery is not _DROP:
        actual = _actual_project_file_view(state, key, doc_id, actual_base_revision)
        if recovery["revision"] != actual_base_revision or _project_file_json(
            recovery["expected"]
        ) != _project_file_json(actual):
            return "unconfirmed"
        incoming = edit["axis"]
        if (
            incoming is None
            or (row is not None and incoming == row["axis"])
            or (
                row is not None
                and row["target"] is not None
                and incoming == row["target"]["synced_axis"]
            )
        ):
            return "superseded"
        return "accepted"
    if row is None:
        return "accepted" if edit["base_axis"] is None else "unconfirmed"
    if not row["axis_known"] or row["working_revision"] != actual_base_revision:
        return "unconfirmed"
    current, incoming = row["axis"], edit["axis"]
    if (
        current is not None
        and incoming is not None
        and current["editor_id"] == incoming["editor_id"]
    ):
        return "accepted" if incoming["sequence"] >= current["sequence"] else "superseded"
    if current is not None and incoming is None:
        return "superseded"
    if current == incoming or current == edit["base_axis"]:
        return "accepted"
    return "superseded"


def prepare_project_file_edit(
    doc_id: str,
    key: str,
    edit: object,
    *,
    actual_base_revision: str | None,
    recovery: object = _DROP,
) -> dict:
    """调用方持槽位文档锁，写前用实际正文 revision 核轴；commit_slot 复用同一判据。"""
    _project_file_address(key, doc_id)
    validate_project_file_edit(edit, actual_base_revision, recovery=recovery)
    with _LOCK:
        state, _status = _read()
        return {
            "state": _prepare_project_file_edit(
                state, doc_id, key, edit, actual_base_revision, recovery=recovery
            )
        }


def reserve_project_file(
    key: str,
    doc_id: str,
    *,
    name: str,
    file: str,
    autosave_revision: str | None,
    axis: object,
    expected_binding_sequence: int | None = None,
    actual_autosave_revision: object = _DROP,
) -> dict:
    """明确 save/open 接纳意图时预留序；不改 target/用户轴，不代表正文写成。"""
    _project_file_address(key, doc_id)
    if (
        not _target_names({"name": name, "file": file})
        or not _revision_value(autosave_revision)
        or not _axis_value(axis)
    ):
        raise ValueError("无效的项目文件关联")
    if expected_binding_sequence is not None and not _positive_sequence(expected_binding_sequence):
        raise ValueError("无效的项目文件关联代次")
    if actual_autosave_revision is not _DROP and not _revision_value(actual_autosave_revision):
        raise ValueError("无效的自动保存正文证据")
    with _LOCK:
        state, _status = _read()
        row = _project_file_row(state, key, doc_id, create=True)
        if actual_autosave_revision is not _DROP and actual_autosave_revision != autosave_revision:
            return {"state": "unconfirmed"}
        target_sequence = row["target"]["sequence"] if row["target"] else None
        if target_sequence != expected_binding_sequence:
            return {"state": "superseded"}
        if (
            not _project_file_view(state, key, doc_id)["edit"]["known"]
            or row["working_revision"] != autosave_revision
            or row["axis"] != axis
        ):
            return {"state": "unconfirmed"}
        sequence = row["intent_sequence"] + 1
        if sequence > _MAX_INTENT_SEQUENCE:
            raise SessionStateUnavailable("项目文件关联序号已耗尽")
        ticket = {
            "sequence": sequence,
            "binding_sequence": target_sequence or 0,
            "name": name,
            "file": file,
            "autosave_revision": autosave_revision,
            "axis": copy.deepcopy(axis),
        }
        row["intent_sequence"], row["pending"] = sequence, ticket
        _write(state)
        return {"state": "reserved", "ticket": copy.deepcopy(ticket)}


def commit_project_file(key: str, doc_id: str, ticket: object, *, revision: str) -> dict:
    """仅正文成功后调用；旧票据不能改绑，完整票据逐字段核服务器 pending。"""
    _project_file_address(key, doc_id)
    if not _ticket_value(ticket) or not isinstance(revision, str) or not _revision_value(revision):
        raise ValueError("无效的项目文件保存回执")
    with _LOCK:
        state, _status = _read()
        row = _project_file_row(state, key, doc_id)
        if row is None or row["pending"] != ticket or row["intent_sequence"] != ticket["sequence"]:
            return {"state": "superseded"}
        target_sequence = row["target"]["sequence"] if row["target"] else 0
        if target_sequence != ticket["binding_sequence"]:
            return {"state": "superseded"}
        row["target"] = {
            "sequence": ticket["sequence"],
            "name": ticket["name"],
            "file": ticket["file"],
            "revision": revision,
            "synced_axis": copy.deepcopy(ticket["axis"]),
        }
        row["pending"] = None
        _write(state)
        return {"state": "bound", **_project_file_view(state, key, doc_id)}


def pending_project_file(key: str, doc_id: str, sequence: int, *, name: str, file: str) -> dict:
    """HTTP 只需意图序号；app 规范目标后从服务器取完整票据，commit 仍会重核。"""
    _project_file_address(key, doc_id)
    if not _positive_sequence(sequence) or not _target_names({"name": name, "file": file}):
        raise ValueError("无效的项目文件关联意图")
    with _LOCK:
        state, _status = _read()
        row = _project_file_row(state, key, doc_id)
        ticket = row["pending"] if row else None
        if (
            ticket is None
            or ticket["sequence"] != sequence
            or (ticket["name"], ticket["file"]) != (name, file)
        ):
            return {"state": "superseded"}
        return {"state": "pending", "ticket": copy.deepcopy(ticket)}


def commit_project_layout(
    key: str, doc_id: str, expected: dict, *, name: str, file: str, revision: str
) -> dict:
    """项目工作副本已写成；只推进同一次槽位保存的绑定，不越过较晚的显式意图。"""
    _project_file_address(key, doc_id)
    if not _target_names({"name": name, "file": file}) or not _revision_value(revision):
        raise ValueError("无效的项目工作副本回执")
    with _LOCK:
        state, _status = _read()
        row = _project_file_row(state, key, doc_id)
        if row is None or row["pending"] is not None:
            return {"state": "superseded"}
        view = _project_file_view(state, key, doc_id)
        # `binding` 与 `intent_sequence` 挡住「越过更晚的显式意图」（另存为 / 重新绑定）。
        # `edit` 不比：那是**写槽位那一刻**的编辑轴，而项目文件是在槽位锁**之外**写的，
        # 这中间用户完全可能又改了一笔（axis 前进了）。正文已经写成 `revision` 是事实，
        # 用户又编辑一笔只是让新 target 立刻落后——不是「这次推进该作废」。
        # 比了 `edit` 的后果是 target 停在旧版：下一次保存带着旧基线撞自己刚写下的那份，
        # 409 之后合并判据又看不到「只有 Agent 写过」而弹冲突框（2026-12-01 CI：agent-merge）。
        if any(view[k] != expected.get(k) for k in ("intent_sequence", "binding")):
            return {"state": "superseded"}
        if not view["edit"]["known"]:
            return {"state": "unconfirmed"}
        # 写进命名文件的是**写槽位那一刻**的那份正文，所以 `synced_axis` 记 `expected` 里的轴（服务端
        # `commit_slot` 在同一次保存里算出的视图，不是客户端给的），**不是**此刻的 `row["axis"]`：
        # 若这段空档里另一次槽位 PUT 把轴从 A 推到 B，记成 B 会让权威绑定对 B 报 `dirty: false`，
        # 持有 B 的客户端据此发布干净绑定，`bindingForReuse()` 就可能把较旧的命名文件重新载入、
        # 盖掉较新的工作副本。记 A 则 row["axis"] (B) != synced_axis (A)，后来的编辑保持 dirty。
        written = expected.get("edit")
        written_axis = written.get("axis", _DROP) if isinstance(written, dict) else _DROP
        if written_axis is _DROP or not _axis_value(written_axis):
            return {"state": "unconfirmed"}
        sequence = row["intent_sequence"] + 1
        if sequence > _MAX_INTENT_SEQUENCE:
            raise SessionStateUnavailable("项目文件关联序号已耗尽")
        row["intent_sequence"] = sequence
        row["target"] = {
            "sequence": sequence,
            "name": name,
            "file": file,
            "revision": revision,
            "synced_axis": copy.deepcopy(written_axis),
        }
        _write(state)
        return {"state": "bound", **_project_file_view(state, key, doc_id)}


def _cancel_project_file_pending(state: dict, row: dict | None, ticket: object) -> dict:
    if row is None or ticket is None or row["pending"] != ticket:
        return {"state": "superseded"}
    row["pending"] = None
    _write(state)
    return {"state": "cancelled"}


def cancel_project_file(key: str, doc_id: str, ticket: object) -> dict:
    _project_file_address(key, doc_id)
    if not _ticket_value(ticket):
        raise ValueError("无效的项目文件关联票据")
    with _LOCK:
        state, _status = _read()
        row = _project_file_row(state, key, doc_id)
        return _cancel_project_file_pending(state, row, ticket)


def cancel_project_file_intent(key: str, doc_id: str, sequence: int) -> dict:
    """HTTP 取消只携序数；同一会话锁内匹配当前 pending，不接客户端票据或目标。"""
    _project_file_address(key, doc_id)
    if not _positive_sequence(sequence):
        raise ValueError("无效的项目文件关联意图")
    with _LOCK:
        state, _status = _read()
        row = _project_file_row(state, key, doc_id)
        ticket = row["pending"] if row else None
        if ticket is not None and ticket["sequence"] != sequence:
            ticket = None
        return _cancel_project_file_pending(state, row, ticket)


def snapshot() -> dict:
    """整份状态的一份拷贝（测试与诊断用；不回给前端——里面有项目路径）。"""
    with _LOCK:
        state, _status = _read()
    return _public(state)


def read_status() -> str:
    """当前读取结果四档之一。不写任何东西（不留损坏副本、不建锁文件）。

    只读路径**不拿锁**：主文件只会被 `atomicio` 整份原子替换，读到的永远是完整的一份（旧或新）。"""
    return _load(preserve=False).status


def read_readonly() -> tuple[dict, str]:
    """`(state, status)`，**不写任何东西、不拿锁**——候选发现这类只读端点用。"""
    loaded = _load(preserve=False)
    return _public(loaded.state), loaded.status


# ------------------------------- 归属判据 ----------------------------------


class ForeignLayoutError(Exception):
    """这份排版的槽位记在**别的项目**名下，不能记成这个项目「上次开着的」。"""


def owner_conflict(state: dict, doc_id: str, key: str | None) -> bool:
    """槽位 `doc_id` **确知**属于别的项目（`key` 为 `None` = 没开项目那一组）。

    「确知」= owners 里有这条记录且不是 `key`；没有记录是「不知道」，不算冲突（第一次自动保存
    之前就会先记 last）。前端的同一条判据是 `web/src/lib/docOwnership.isForeignDocument`（按本机
    「最近文档」索引），两侧互为纵深（#715 验收 P1：稳定端口之后两个项目共用一个 origin，前端把
    项目 F 的排版当成新项目 G 的「上次开着的」装进来并记下，而这里的 owners 明明记着它属于 F）。

    本函数只看记录；**记录是否还可信**（`owner_revisions` 与槽位当前 revision）由调用方先用
    `owner_is_stale` 判，待核对的归属按「不知道」处理。
    """
    owners_ = state["owners"]
    return doc_id in owners_ and owners_[doc_id] != key


def owner_is_stale(state: dict, doc_id: str, current_revision: str | None) -> bool:
    """归属记录与槽位正文对不上：记下归属那一刻的 revision ≠ 槽位现在的 revision。

    没有 `owner_revisions` 记录（旧记录）或拿不到当前 revision（槽位不在 / 读不出）回 False：
    按现状信任——这是兼容边界，不是保证。"""
    recorded = state["owner_revisions"].get(doc_id)
    return recorded is not None and current_revision is not None and recorded != current_revision


def owner_status_in(
    state: dict, doc_id: str, key: str | None, current_revision: str | None = None
) -> tuple[str | None, bool]:
    """owners 对「槽位是不是 `key` 的」怎么说：`(verdict, verified)`。

    verdict：`"this"` / `"other"` / `"unverified"`（有记录但与槽位正文对不上，待核对）/
    `None`（没有记录 = 不知道）。`verified`：`this`/`other` 且 revision 一致或为旧记录。"""
    owners_ = state["owners"]
    if doc_id not in owners_:
        return None, False
    if owner_is_stale(state, doc_id, current_revision):
        return "unverified", False
    return ("this" if owners_[doc_id] == key else "other"), True


def owner_verdict(doc_id: str, key: str | None, current_revision: str | None = None) -> str | None:
    """`owner_status_in` 的取状态版：`"this"` / `"other"` / `"unverified"` / `None`。"""
    with _LOCK:
        state, _status = _read()
    return owner_status_in(state, doc_id, key, current_revision)[0]


# ------------------------------- last --------------------------------------


def view_for(
    key: str | None,
    rev_of: Callable[[str], str | None] | None = None,
    lock_of: Callable[[str], ContextManager[Any]] | None = None,
    *,
    include_open_intent: bool = False,
) -> dict:
    """这个项目（`None` = 没开项目）的 `{last, prev, pending, index}`。

    每个指针指着的槽位**确知属于别的项目**时回 `None`（修复之前的版本可能已经把别的项目的排版
    记到这个项目名下，#715 验收 P1）；归属待核对的（`owner_is_stale`）不算「确知」，照回。
    `rev_of(doc_id)` 回槽位当前 revision，在会话锁**外**调用（不在锁内读正文）；不给就不核新鲜度。
    端点给 `lock_of` 时逐指针取槽位文档锁，在锁里重读会话状态与 revision；指针换了槽位就重试。
    整组指针在收集前后也要相同，否则从头重读；不能把不同代的 last / prev 拼成完整会话。
    给了 `rev_of` 时每个指针多一个 `revision`：校验用的那份快照的 revision，见上。
    `include_open_intent=True` 才附打开意图；默认响应逐字段保持旧合同。
    """

    def degraded():
        result = {**dict.fromkeys(POINTERS), "index": STATUS_DEGRADED}
        if include_open_intent:
            result["open_intent"] = {"version": OPEN_INTENTS_VERSION, "status": "unavailable"}
        return result

    seen_degraded = False
    for _group_attempt in range(3):
        with _LOCK:
            state, status = _read()
        seen_degraded |= status == STATUS_DEGRADED
        if seen_degraded:
            # 未来格式可能有可解析的旧字段，但这些指针的语义/归属未必仍可信。
            return degraded()
        baseline = _group_view(state, key)
        baseline_intent = _intent_view(state, key) if include_open_intent else None
        out: dict[str, Any] = {}
        changed_group = False
        unstable = False
        for name in POINTERS:
            for _pointer_attempt in range(3):
                entry = _group_view(state, key).get(name)
                if not entry:
                    out[name] = None
                    break
                with lock_of(entry["doc_id"]) if lock_of is not None else nullcontext():
                    if lock_of is not None:
                        with _LOCK:  # 固定顺序：文档锁 → 会话锁
                            state, status = _read()
                        seen_degraded |= status == STATUS_DEGRADED
                        fresh_group = _group_view(state, key)
                        changed_group |= fresh_group != baseline
                        if include_open_intent:
                            changed_group |= _intent_view(state, key) != baseline_intent
                        fresh = fresh_group.get(name)
                        if fresh is None:
                            out[name] = None
                            break
                        if fresh["doc_id"] != entry["doc_id"]:
                            # 本组指针已指向另一槽位；释放旧锁后锁新槽位。
                            continue
                        entry = fresh
                    current = None
                    if rev_of is not None:
                        try:
                            current = rev_of(entry["doc_id"])
                        except OSError:
                            current = None
                    # 确知别人的 / 归属待核对 → 不自动恢复，留给候选发现的 unknown 范围。
                    unusable = owner_conflict(state, entry["doc_id"], key) or owner_is_stale(
                        state, entry["doc_id"], current
                    )
                    out[name] = None if unusable else dict(entry)
                    if not unusable and rev_of is not None:
                        # revision 和归属来自该槽位锁内的同一份状态与正文。
                        out[name]["revision"] = current
                    break
            else:
                unstable = True
                break
        with _LOCK:
            final_state, final_status = _read()
        seen_degraded |= final_status == STATUS_DEGRADED
        stable_intent = not include_open_intent or _intent_view(final_state, key) == baseline_intent
        if (
            not unstable
            and not changed_group
            and stable_intent
            and _group_view(final_state, key) == baseline
        ):
            if seen_degraded:
                return degraded()
            out["index"] = final_status
            if include_open_intent:
                out["open_intent"] = baseline_intent
            return out
    # 状态一直在移动，返回可重试的退化结果，绝不把混代指针当成完整快照。
    return degraded()


def last_for(key: str | None, rev_of: Callable[[str], str | None] | None = None) -> dict | None:
    """这个项目上次开着的（durable）排版 `{doc_id, name, at}`；没记过 / 指着别的项目的回 `None`。"""
    return view_for(key, rev_of)["last"]


def _promote(group: dict, entry: dict) -> None:  # entry["at"] 由调用方用 `_next_at` 取
    """`entry` 成为 durable last：旧 last（若是另一份）退成 prev；pending 清掉（它要么就是 `entry`，
    要么已被这次更晚的 durable 取代）。"""
    cur = group.get("last")
    if cur and cur["doc_id"] != entry["doc_id"]:
        group["prev"] = cur
    group["last"] = entry
    group.pop("pending", None)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _next_at(group: dict) -> int:
    """本组下一个 durable 打开的 `at`：**严格大于**本组已有的 last / pending 的 `at`（时钟回拨、同一毫秒也一样）。
    `at` 是前端判「谁更晚」的排序令牌，明确再次打开同一份排版也必须让它前进。"""
    floor = max((group[n]["at"] for n in ("last", "pending") if group.get(n)), default=-1)
    return max(_now_ms(), floor + 1)


def set_last(
    key: str | None,
    doc_id: str,
    name: str,
    *,
    slot_ok: bool = True,
    current_revision: str | None = None,
    slot_check: Callable[[], bool] | None = None,
    repair: bool = False,
) -> dict:
    """记「这个项目现在想打开这份排版」。

    `slot_ok`：调用方（app，在槽位的文档锁里、会话锁外）验证过槽位文件存在且过了
    `loads_document` + `validate_document`。

    * True → durable：`prev ← 旧 last`（若是另一份）、`last ← 新`，指着同一份的 pending 清掉；
      回 `{"last": ..., "state": "durable"}`；
    * False → 只写 `pending`（替换旧 pending），**durable last 不动**——否则旧前端「先 PUT last、
      再首次自动保存」的正常顺序会留下一个指着不存在槽位的 last；回
      `{"last": <durable 或 None>, "pending": ..., "state": "pending"}`。

    `current_revision`：保留的参数，不再影响冲突判据（待核对的归属照样算冲突）。
    `slot_check`：在**持着跨进程会话锁、发布 durable last 之前**再看一眼槽位还是不是验证过的那一份
    （app 传一个只 stat 的回调：文件在、`(mtime_ns, size)` 没变）；不是 → 按 pending 记，不发布 durable。
    它和槽位删除（`delete_slot` / `remove_slot_unless_protected` 在会话锁里 unlink）被同一把跨进程锁串行：
    另一个进程在「验证」与「发布」之间删掉槽位，这里要么看到它已没了（记 pending），要么它在我们之后才删
    （此时 last 已发布、删除方在锁里重判保护，删不掉）。回调里不许解析正文、不许取文档锁。
    `repair=True` 只确认共享账本已有的同一意图，不分新序号；新目标已取代它时回 superseded，
    缺证据回 unconfirmed，二者均不改盘。没有意图记录（旧状态）时照旧补推。
    `ValueError`：doc_id 形状不对 / name 不是字符串。`ForeignLayoutError`：槽位确知属于别的项目
    （`owner_conflict`），一个字节都不写。`SessionStateUnavailable` / `atomicio.AtomicWriteError`：写不进去。
    """
    if type(repair) is not bool:
        raise ValueError("repair 必须是布尔值")
    if not valid_doc_id(doc_id):
        raise ValueError("doc_id 形状不对")
    if not isinstance(name, str):
        raise ValueError("name 必须是字符串")
    name = name[:MAX_NAME_CHARS]
    with _LOCK:
        state, _status = _read()
        # 待核对的归属**不**解除冲突：记录说是别的项目的，正文被动过也不能让另一个项目认领它
        if owner_conflict(state, doc_id, key):
            raise ForeignLayoutError(doc_id)
        group = _group(state, key)
        cur = group.get("last")
        pend = group.get("pending")
        if slot_ok and slot_check is not None and not slot_check():
            slot_ok = False
        if repair:
            if state.get("_readonly"):
                raise SessionStateUnavailable(state["_readonly"])
            intent = _intent_view(state, key)
            if intent["status"] == "unavailable":
                raise SessionStateUnavailable("打开意图不可用，拒绝补推")
            # `untracked` = 这一组还没有意图记录（旧状态）：docstring 承诺照旧补推，
            # 落到下面的正常写入；其余状态才只确认、不新开意图。
            if intent["status"] != "untracked":
                response = {"last": dict(cur) if cur else None}
                if intent["status"] != "ok":
                    return {**response, "state": "unconfirmed"}
                latest = intent["latest"]
                if latest is None or latest["doc_id"] != doc_id:
                    return {**response, "state": "superseded"}
                if latest["pointer"] == "last":
                    return {**response, "state": "durable" if slot_ok else "unconfirmed"}
                if not slot_ok:
                    return {**response, "pending": dict(pend), "state": "pending"}
                _promote(group, {**pend, "at": _next_at(group)})
                _write(state)
                return {"last": dict(group["last"]), "state": "durable"}
        if slot_ok:
            # durable 打开**总是**前进 `at` 并写盘，哪怕 (doc_id, name) 没变：再次明确打开同一份排版
            # 是比别的 profile 里还悬着的 pending 更晚的意图，令牌不前进的话那个 pending 会被当成更新的而翻案。
            # （「同值不写」只留给 `record_owner` / `commit_slot` 这类每次保存都调的路径；前端自己对每帧推送去重）
            entry = {"doc_id": doc_id, "name": name, "at": _next_at(group)}
            if cur and cur["doc_id"] == doc_id:
                group["last"] = entry  # prev 不动
            else:
                _promote(group, entry)
            # pending 只是「最新的、还没 durable 的意图」：更晚的 durable 打开取代它，不管它指着谁
            # （否则 A→B(pending)→A(durable) 之后 B 的首次保存会把过期的 pending 晋升、顶掉 A）
            group.pop("pending", None)
            _record_open_intent(state, key, doc_id, "last")
            _write(state)
            return {"last": dict(group["last"]), "state": "durable"}
        changed_pending = not (pend and pend["doc_id"] == doc_id and pend["name"] == name)
        if changed_pending:
            group["pending"] = {"doc_id": doc_id, "name": name, "at": _now_ms()}
        recorded = _record_open_intent(state, key, doc_id, "pending")
        if changed_pending or recorded:
            _write(state)
        return {
            "last": dict(cur) if cur else None,
            "pending": dict(group["pending"]),
            "state": "pending",
        }


# ------------------------------- owners ------------------------------------


def commit_slot(
    doc_id: str,
    key: str | None | Any,
    revision: str,
    *,
    project_file_edit: object = _DROP,
    actual_base_revision: object = _DROP,
    project_file_recovery: object = _DROP,
) -> dict:
    """正文刚落盘成功的**同一个提交**：记归属、记归属对应的正文 revision、晋升匹配的 pending。

    调用方（`PUT /api/autosave/<id>`）在槽位的 `_document_lock` 里调，所以「这份正文是谁的」与
    「正文本身」按同一个顺序提交——旧请求的元数据不会在新正文之后把归属改回去（锁顺序：文档锁→
    会话锁）。**这不是跨文件崩溃事务**：进程死在两个文件之间时 `owner_revisions` 与槽位对不上，
    该归属被当成待核对（`owner_is_stale`）。

    `key` 是 `UNKNOWN`（pj 已失效，归属不知道）：什么都不记、不晋升。
    回 `{"owner": "recorded"|"unchanged"|"skipped", "promoted": bool}`。
    `SessionStateUnavailable` / `AtomicWriteError`（都是 `OSError`）：元数据没提交，正文不受影响。
    """
    has_edit = project_file_edit is not _DROP
    if project_file_recovery is not _DROP and not has_edit:
        raise ValueError("项目文件恢复必须携带用户编辑轴")
    if has_edit:
        validate_project_file_edit(
            project_file_edit, actual_base_revision, recovery=project_file_recovery
        )
        if not isinstance(revision, str) or not _revision_value(revision):
            raise ValueError("无效的自动保存 revision")
        if key is not None and key is not UNKNOWN:
            _project_file_address(key, doc_id)
        if project_file_recovery is not _DROP:
            _project_file_address(key, doc_id)
    if key is UNKNOWN or not valid_doc_id(doc_id) or not isinstance(revision, str) or not revision:
        return {"owner": "skipped", "promoted": False}
    with _LOCK:
        state, _status = _read()
        project_file_state = "skipped"
        binding_row = None
        if isinstance(key, str):
            if has_edit:
                project_file_state = _prepare_project_file_edit(
                    state,
                    doc_id,
                    key,
                    project_file_edit,
                    actual_base_revision,
                    recovery=project_file_recovery,
                )
                # 编辑轴这次没被采纳**不等于**正文不属于这个项目：归属与归属对应的 revision
                # 仍然要记（它决定这份槽位下次归谁、以及 `project_file` 视图的 known）。
                # 以前在这里整段 return，于是正文写成了、`binding_view` 却是 None，
                # `commit_project_layout` 根本不会被调用，项目的 target 永远停在旧版：
                # 下一次保存带着旧基线撞自己刚写下的那份（2026-12-01 CI：agent-merge）。
                # 轴不采纳时下面只跳过轴字段，不跳过 ownership。
                if project_file_state != "accepted":
                    binding_row = None
                else:
                    binding_row = _project_file_row(state, key, doc_id, create=True)
            else:
                binding_row = _project_file_row(state, key, doc_id)
        owners_ = state["owners"]
        revisions = state["owner_revisions"]
        changed = False
        result = "unchanged"
        if binding_row is not None:
            next_axis = (
                copy.deepcopy(project_file_edit["axis"]) if has_edit else binding_row["axis"]
            )
            known = has_edit
            if (
                binding_row["working_revision"],
                binding_row["axis"],
                binding_row["axis_known"],
            ) != (revision, next_axis, known):
                binding_row["working_revision"], binding_row["axis"], binding_row["axis_known"] = (
                    revision,
                    next_axis,
                    known,
                )
                changed = True
        if not (doc_id in owners_ and owners_[doc_id] == key and revisions.get(doc_id) == revision):
            owners_[doc_id] = key
            revisions[doc_id] = revision
            changed = True
            result = "recorded"
        promoted = False
        group = _group_view(state, key)
        pend = group.get("pending")
        if pend and pend["doc_id"] == doc_id:
            _promote(group, {**pend, "at": _next_at(group)})
            changed = True
            promoted = True
        if changed:
            _write(state)
        response = {"owner": result, "promoted": promoted}
        if has_edit:
            response["project_file"] = {"state": project_file_state}
            if isinstance(key, str):
                response["project_file"].update(_project_file_view(state, key, doc_id))
        return response


def record_owner(doc_id: str, key: str | None, revision: str | None = None) -> bool:
    """记下自动保存槽位 `doc_id` 属于哪个项目（`None` = 没开项目）。已经是它就不写，回 False。

    不带 `revision` 的是旧接口（没有正文对照的归属）：归属变了就丢掉旧的 `owner_revisions`。
    app 的保存路径走 `commit_slot`，不走这里。
    """
    if not valid_doc_id(doc_id):
        return False
    with _LOCK:
        state, _status = _read()
        owners_ = state["owners"]
        revisions = state["owner_revisions"]
        same_owner = doc_id in owners_ and owners_[doc_id] == key
        if same_owner and (revision is None or revisions.get(doc_id) == revision):
            return False
        owners_[doc_id] = key
        if revision is not None:
            revisions[doc_id] = revision
        else:
            revisions.pop(doc_id, None)
        _write(state)
        return True


def owners() -> dict[str, str | None]:
    with _LOCK:
        state, _status = _read()
    return dict(state["owners"])


def _protected(state: dict) -> set[str]:
    ids: set[str] = set()
    for group in [*state["projects"].values(), state["no_project"]]:
        for name in POINTERS:
            entry = group.get(name)
            if entry:
                ids.add(entry["doc_id"])
    return ids


def protected_doc_ids() -> set[str]:
    """各组 `last` / `prev` / `pending` 指着的排版：槽位清理永不删它们（删了就是下次启动的「找不到上次排版」）。

    这只是**一张快照**：拿到之后别的请求随时可能把某个旧槽位记成新的 last。真正删槽位的
    那一下要走 `remove_slot_unless_protected`，在同一把锁里重判。"""
    with _LOCK:
        state, _status = _read()
    return _protected(state)


def _forget_project_files(state: dict, gone: set[str] | None, *, key: object = _DROP) -> bool:
    data, reason = _project_files_data(state)
    if reason:
        raise SessionStateUnavailable(reason)
    if data is _DROP:
        return False
    changed = False
    for project, records in data["projects"].items():
        if key is not _DROP and project != key:
            continue
        for doc_id, row in records.items():
            if gone is not None and doc_id not in gone:
                continue
            if (
                row["target"] is None
                and row["pending"] is None
                and row["working_revision"] is None
                and row["axis"] is None
                and row["axis_known"]
            ):
                continue
            if row["intent_sequence"] >= _MAX_INTENT_SEQUENCE:
                raise SessionStateUnavailable("项目文件关联序号已耗尽")
            row.update(
                {
                    "intent_sequence": row["intent_sequence"] + 1,
                    "working_revision": None,
                    "axis": None,
                    "axis_known": True,
                    "target": None,
                    "pending": None,
                }
            )
            changed = True
    return changed


def _forget_locked(state: dict, gone: set[str]) -> tuple[list[str], bool]:
    """在 `_LOCK` 里改 `state`：删掉这些槽位的归属与指向它们的 last / prev / pending。回（删掉的归属，改没改）。"""
    removed = sorted(d for d in gone if d in state["owners"])
    for d in removed:
        del state["owners"][d]
    changed = _forget_project_files(state, gone) or bool(removed)
    for d in gone:
        if d in state["owner_revisions"]:
            del state["owner_revisions"][d]
            changed = True
    for group in [*state["projects"].values(), state["no_project"]]:
        for name in POINTERS:
            entry = group.get(name)
            if entry and entry["doc_id"] in gone:
                del group[name]
                changed = True
    state["projects"] = {k: g for k, g in state["projects"].items() if g}
    return removed, changed


def forget_documents(doc_ids: Iterable[str]) -> list[str]:
    """这些槽位没了（被删 / 被清理）：删掉它们的归属，以及指向它们的 last / prev / pending 记录。"""
    gone = {d for d in doc_ids if isinstance(d, str)}
    if not gone:
        return []
    with _LOCK:
        state, _status = _read()
        removed, changed = _forget_locked(state, gone)
        if changed:
            _write(state)
        return removed


def remove_slot_unless_protected(doc_id: str, remove: Callable[[], bool]) -> bool:
    """清理删一个槽位：**同一把锁里**重判「它此刻是不是某组的 last / prev / pending」、删文件、忘掉它的记录。

    `protected_doc_ids()` 的快照拿到之后，并发的 `set_last` 可能正把这个旧槽位记成某个项目
    的新 last；快照判、事后删，就会删掉那份并在 `forget_documents` 里把刚写的 last 一起抹掉
    （#719 Codex P1）。在这里判与删之间 `set_last` 插不进来：要么它先写（这里看到、不删），
    要么它后写（槽位已删、记录已忘，它记下的 last 由那个标签页下一次自动保存重新落盘）。

    读不到可信的状态（`degraded`）时**不删**：不知道哪些槽位受保护，就当都受保护。

    `remove()` 真删文件，回是否删了（调用方在文件自己的锁里、带 mtime 重判）。回是否删了。
    会话状态写不进去不影响「文件已删」这个事实：只记日志，孤儿记录由下一次清理的
    `drop_owners_not_in` 收拾。
    """
    with _LOCK:
        state, status = _read()
        if status == STATUS_DEGRADED or doc_id in _protected(state):
            return False
        if not remove():
            return False
        _removed, changed = _forget_locked(state, {doc_id})
        if changed:
            try:
                _write(state)
            except OSError as exc:
                LOG.warning("清理后会话状态没跟上（%s）", exc)
        return True


def delete_slot(doc_id: str, remove: Callable[[], bool]) -> bool:
    """用户明确删一个槽位（`DELETE /api/autosave/<id>`）：**在跨进程会话锁里** unlink、忘掉它的记录。

    与 `remove_slot_unless_protected` 的区别：显式删除不受保护（用户要它没了），但同样把「删」放进
    会话锁，和别的进程的 `set_last` 发布串行。`remove()` 真删文件，回是否已不在；会话状态写不进去
    只记日志（文件已删是事实）。锁拿不到抛 `SessionStateUnavailable`，此时文件没动。"""
    with _LOCK:
        state, _status = _read()
        reason = _metadata_reason(state)
        if reason:
            raise SessionStateUnavailable(reason)
        gone = remove()
        if gone:
            _removed, changed = _forget_locked(state, {doc_id})
            if changed:
                try:
                    _write(state)
                except OSError as exc:
                    LOG.warning("删除槽位后会话状态没跟上（%s）", exc)
        return gone


def drop_owners_not_in(existing: set[str], still_exists: Callable[[str], bool]) -> int:
    """把磁盘上已经不在的槽位从 owners 里拿掉（槽位被外部删掉时 owners 不会自己缩）。

    `existing` 是调用方扫描目录时的快照，只用来挑**候选**；真正删之前在会话状态锁里用
    `still_exists(doc_id)` 当场再看一眼文件：快照之后并发的自动保存可能刚建出那个槽位并记下
    归属，按快照删会让它永远没有归属、从此不进配额（#719 Codex P2）。`commit_slot` 持同一把锁，
    所以「重看 → 删」之间插不进新的归属。
    """
    with _LOCK:
        state, status = _read()
        if status == STATUS_DEGRADED:
            return 0
        stale = [d for d in state["owners"] if d not in existing and not still_exists(d)]
        if not stale:
            return 0
        for d in stale:
            del state["owners"][d]
            state["owner_revisions"].pop(d, None)
        _write(state)
        return len(stale)


def forget_project(key: str | None, doc_ids: Iterable[str] = ()) -> bool:
    """清掉一个项目的 last / prev / pending 与给定槽位的归属（教程重置用，ADR 0039 §5）。"""
    gone = {d for d in doc_ids if isinstance(d, str)}
    with _LOCK:
        state, _status = _read()
        changed = _forget_project_files(state, None, key=key)
        if key is None:
            if state["no_project"]:
                state["no_project"] = {}
                changed = True
        elif key in state["projects"]:
            del state["projects"][key]
            changed = True
        for d in gone:
            if d in state["owners"]:
                del state["owners"][d]
                changed = True
            if d in state["owner_revisions"]:
                del state["owner_revisions"][d]
                changed = True
        if changed:
            _write(state)
        return changed


# ------------------------------- 导出默认值 ----------------------------------


def read_export_defaults() -> dict | None:
    """数据目录里的导出默认值；没存过 / 坏了回 `None`（前端退回它自己的默认值）。"""
    with _PREFS_LOCK:
        try:
            raw = export_defaults_path().read_bytes()
        except OSError:
            return None
        try:
            data = documents.loads_document(raw)
        except ValueError:
            return None
    value = data.get("defaults") if isinstance(data, dict) else None
    return value if isinstance(value, dict) else None


def write_export_defaults(value: object) -> dict:
    """整份替换导出默认值。`ValueError`：不是对象 / 太大 / 含非有限数。"""
    if not isinstance(value, dict):
        raise ValueError("导出默认值必须是 JSON 对象")
    try:
        size = len(atomicio.dumps_json(value))
    except atomicio.AtomicWriteError as exc:
        raise ValueError(str(exc)) from exc
    if size > MAX_EXPORT_DEFAULTS_BYTES:
        raise ValueError("导出默认值太大")
    with _PREFS_LOCK:
        # 已有的文件读不动、或来自更新的 Tavotto（未知 version）：不整份替换——那会让降级版本毁掉更新版本的设置
        try:
            existing = export_defaults_path().read_bytes()
        except FileNotFoundError:
            existing = None
        except OSError as exc:
            raise SessionStateUnavailable(f"导出默认值读不动，拒绝覆盖：{exc}") from exc
        if existing is not None:
            data = _parse_bytes(existing)
            if data is not None and _is_future(data):
                raise SessionStateUnavailable("导出默认值来自更新的 Tavotto，拒绝覆盖")
        atomicio.write_json(
            export_defaults_path(), {"version": FORMAT_VERSION, "defaults": value}, indent=1
        )
    return value
