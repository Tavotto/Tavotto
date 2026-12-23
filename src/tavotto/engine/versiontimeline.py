"""版本时间线的读写编排：桌面端点（`app.py` 的 `/api/versions/…`）与宿主插件（`tavotto_versions`，ADR 0248 第 4 期）共用这一份。

存储本身（信封 + 索引、迁移、策略）早就在 `engine/versionstore.py`；这里是它**上面**那一层——此前只写在 `app.py` 里：
旧单文件的只读时间线、新存储的读写时间线、「写之前先把旧文件迁进新存储」、节点的元信息（`version_meta`）、
「内容与上一条相同就不记」的判据、命名节点的字节预算、新建一个节点的整段事务（`create_version`）。
搬进引擎之后桌面与插件走同一条写入，不会各写一份「什么算同一版」「命名节点占满了怎么办」。

**行为与响应逐字不变**：`app.py` 的同名私有函数 / 类改为对这里的薄转调（以 `tests/test_versions*.py`、`test_layout_timeline.py` 全绿为验收）。
需要被测试改写的旋钮（`VERSION_KEEP_*`、`_new_version_id`、缩略图清理）由调用方以 `Knobs` 在**调用时刻**交进来，不在这里取常量。

* **不取锁**：写方法与 `create_version` 都在调用方的版本锁（`<doc_id>.versions` 跨进程文档锁，`versions_lock`）内调用。
  锁**不可重入**：持锁期间不要再取任何别的文档锁（与排版文件的锁同一条带时会自锁）。
* **不碰 Flask**：错误用 `TimelineError`（稳定码 + 状态 + 参数），端点翻译成 JSON，插件翻译成 `BridgeError`。
* 纯标准库 + 引擎里的 `versionstore` / `doclock` / `documents` / `projecthistory`（Flask 父进程与 MCP 桥都能 import）。
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import atomicio, doclock, documents, projecthistory, versionstore

LOG = logging.getLogger(__name__)

#: 节点名字的长度上限（字符）。与前端 `VERSION_NAME_MAX`（`web/src/lib/api.ts`）严格同源，
#: 看护在 `tests/test_layout_timeline.py`。没有上限的话，命名节点之间反复改名能把受保护的
#: 字节一直撑大（Codex #679）；上限之内的增长由 `named_budget_refusal` 管。
VERSION_NAME_MAX = 100

#: `TimelineError.code` 的闭集（桌面端点原样转成 JSON 的 `code`，宿主桥折成同名 `BridgeError`）。
#: 码是构造调用的位置参数，源码扫描器看不见，所以在这里列出、由 `tests/test_error_codes.py` 的登记表读取。
ERROR_CODES = (
    "bad_doc_id",
    "version_moment_invalid",
    "version_name_too_long",
    "named_budget_exceeded",
)

#: 缩略图（`<versions>/thumbs/<sid>/<vid>.<ext>`）的扩展名：清理时只认 `VERSION_ID_RE` 形的名字，别的文件不碰
THUMBS_DIRNAME = "thumbs"

#: 一条版本的 `figures` 最多列几张图（传输侧封顶，与「画几个」无关）
VERSION_FIGURES_MAX = 64

#: 内容没变就不记的关键时刻（用户 2026-10-31 裁定）：打开 / 关闭 / 恢复前只说明「这时候长这样」，
#: 与上一条相同时上一条就是它，不记也丢不了任何能恢复的东西。导出 / 保存 / 写回照记：
#: 「投稿前导出过的那一版」这类标记即使内容没变也是用户要找的东西（ADR 0101）。
MOMENTS_SKIPPED_WHEN_UNCHANGED = frozenset({"open", "close", "before_restore"})

is_named = versionstore.is_named
version_kind = versionstore.kind


class TimelineError(Exception):
    """时间线操作被拒。`code` 是稳定码（端点原样回给界面、插件折成 `BridgeError`），`status` 是 HTTP 对应状态。

    磁盘**零改动**——每个抛出点都在写之前。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int = 400,
        params: dict | None = None,
        extra: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.params = params or {}
        #: 随错误一起回的附加字段（命名预算超限带 `budget`）
        self.extra = extra or {}


@dataclass(frozen=True)
class Knobs:
    """调用时刻的旋钮（见模块头）：`app.py` 传它自己那份会被测试改写的，插件传默认。"""

    #: 裁剪策略 `(metas, keep_id) -> kept`；缺省 = 现行 `versionstore.legacy_policy`（默认上限）
    policy: Callable[[list[dict], str | None], list[dict]] = versionstore.legacy_policy
    #: 单文档字节上限（命名节点预算与列表的 `budget`）
    keep_bytes: Callable[[], int] = lambda: versionstore.KEEP_BYTES  # noqa: E731
    #: 取一个新节点 id（`app._new_version_id` 可被测试替换）
    new_id: Callable[[], str] | None = None
    #: 缩略图清理 `(kept_ids) -> None`；`None` = 默认清 `<vdir>/thumbs/<sid>/`
    sweep: Callable[[set], None] | None = None
    #: 取「时钟」：回一个带 `time()` / `strftime(fmt)` 的对象（缺省 = `time` 模块）。`app` 按调用时刻取它自己的 `time`，
    #: 测试替换成确定的假时钟时两条路径同步前进
    clock: Callable[[], object] = lambda: time  # noqa: E731
    #: 「内容相同就不记」的判据 `(ver) -> bool`；`None` = `skippable_when_unchanged`
    skippable: Callable[[dict], bool] | None = None


# ------------------------------------------------------------------ id / 路径

_version_seq = 0
#: 本进程的区分段（6 位十六进制随机数，定长）：两个后端进程共用数据目录时，毫秒时间戳 + 进程内序号会撞 id，
#: 撞了之后缩略图 / 重命名 / 删除按 id 找节点会认错人。定长所以 `(区分段, 序号)` 拼起来不会有歧义。
PROC_TAG = secrets.token_hex(3)


def format_version_id(tag: str, seq: int) -> str:
    """毫秒时间戳 + 进程区分段 + 进程内序号：同毫秒内连续创建（复制紧跟保存）、两个进程同毫秒创建都不碰撞。

    形状仍是 `VERSION_ID_RE`（`v<hex>-<hex>`）。调用方在版本锁内还要对已有 id 核一遍（`fresh_version_id`）。
    格式的唯一出处；`app._new_version_id` 带着自己的（可被测试改写的）区分段 / 序号来调。"""
    return f"v{int(time.time() * 1000):x}-{tag}{seq:x}"


def new_version_id() -> str:
    global _version_seq
    _version_seq += 1
    return format_version_id(PROC_TAG, _version_seq)


def fresh_version_id(existing: list[dict], new_id: Callable[[], str] | None = None) -> str:
    """锁内取一个不与现有节点重名的 id（理论上很少撞；撞了就重取，绝不覆盖别人的节点）。"""
    make = new_id or new_version_id
    taken = {v.get("id") for v in existing}
    while True:
        vid = make()
        if vid not in taken:
            return vid


def sid_of(doc_id: str) -> str:
    """文档 id → 磁盘上的名字（旧文件 `<sid>.json`、新存储 `<sid>.vx/`）。清洗后为空 → `TimelineError`。"""
    sid = re.sub(r"[^\w\-]+", "_", doc_id) if isinstance(doc_id, str) else ""
    if not sid:
        raise TimelineError("bad_doc_id", "文档 id 不合法。", status=400)
    return sid


def versions_lock(vdir: Path, sid: str) -> doclock.DocumentLock:
    """版本时间线「读 → 改 → 整写」的互斥：复用**跨进程**的槽位文档锁，不新造锁。

    **锁名用独立的 `<sid>.versions`，不用 `<sid>.json`**：条带只看文件名，用 `.json` 会与同一文档的自动保存共用
    一个条带，版本追加（要读写几十 MB）持锁期间自动保存就被堵住。**锁不可重入。**
    拿不到（30 s）抛 `layoutsession.SessionStateUnavailable`，此时一个字节没写。"""
    return doclock.document_lock(Path(vdir) / f"{sid}.versions")


def legacy_source(vdir: Path, sid: str, legacy_dir: Path | None) -> Path | None:
    """时间线**此刻实际会读哪个旧单文件**；两个候选都不在就是 `None`。

    旧单文件的读（`LegacyTimeline`）与迁移（`timeline_for_write`）共用这一份，**不许各写一份**：
    两处对「读的是哪个文件」答得不一样的话，迁走的就不是用户看到的那份。
    升级前的历史在数据目录 `layouts/_versions/`（`legacy_dir`）：项目里还没有这份文档的版本文件时继续可见；
    一旦保存过新版本，就以项目里的为准。"""
    p = Path(vdir) / f"{sid}.json"
    if p.is_file():
        return p
    if legacy_dir is None:
        return None
    legacy = Path(legacy_dir) / p.name
    return legacy if legacy.is_file() else None


# ------------------------------------------------------------------ 预算 / 名字


def budget_dict(named_bytes: int, limit: int) -> dict:
    return {"namedBytes": named_bytes, "limit": limit, "namedOver": named_bytes > limit}


def name_refusal(name: str) -> TimelineError | None:
    """名字超长（写之前判、磁盘零改动）；放行回 `None`。"""
    if len(name) <= VERSION_NAME_MAX:
        return None
    return TimelineError(
        "version_name_too_long",
        f"节点名字最长 {VERSION_NAME_MAX} 个字",
        status=400,
        params={"max": VERSION_NAME_MAX},
    )


def named_budget_refusal(named_bytes: int, limit: int) -> TimelineError | None:
    """假如这次操作成功，命名节点（共 `named_bytes` 字节）会不会超出字节上限；超了回错误，放行回 `None`。

    只在操作会**新增**命名节点时调用（命名 / 存为命名 / 复制一个命名节点）；删名字、删节点永远放行——那正是用户腾地方的出口。
    拒绝发生在写之前：磁盘零改动。"""
    budget = budget_dict(named_bytes, limit)
    if not budget["namedOver"]:
        return None
    return TimelineError(
        "named_budget_exceeded",
        "命名节点已经占满了这份排版的时间线空间，这次没有命名——先删掉几个用不到的命名节点。",
        status=409,
        params={
            "used": f"{budget['namedBytes'] / 1048576:.1f}",
            "limit": f"{budget['limit'] / 1048576:.0f}",
        },
        extra={"budget": budget},
    )


# ------------------------------------------------------------------ 内容判据


def skippable_when_unchanged(v: dict) -> bool:
    """这一条与上一条内容相同时可以不记：普通自动检查点，或打开 / 关闭 / 恢复前。命名的永远记。"""
    if not v.get("auto") or is_named(v):
        return False
    moment = v.get("moment")
    return moment is None or moment in MOMENTS_SKIPPED_WHEN_UNCHANGED


def covers(prev: dict, v: dict) -> bool:
    """内容相同的上一条能不能顶替这一条。打开 / 关闭 / 恢复前是关键时刻：在「命名」视图里看得见、容量不够时比普通自动检查点
    后牺牲。上一条只是普通自动检查点时顶替不了——「恢复前」就会只剩一条最先被清掉、命名视图里也找不到的自动节点，回不去恢复前。"""
    if v.get("moment") is None:
        return True
    return version_kind(prev) in ("named", "moment")


def same_as(prev: dict, v: dict) -> bool:
    """同一张画布、同一份内容。画布身份也参与判据：两张画布内容恰好相同（复制一张画布之后很常见）时，只比 doc 会把
    **另一张画布**的检查点判成重复而跳过，于是那张画布在时间线上一个检查点都没有。"""
    if prev.get("_damaged") or v.get("_damaged") or prev.get("doc") is None:
        return False  # 读不出内容的一条不拿来比：不知道就不算相同
    return prev.get("canvasId") == v.get("canvasId") and json.dumps(
        prev.get("doc"), sort_keys=True
    ) == json.dumps(v.get("doc"), sort_keys=True)


# ------------------------------------------------------------------ 节点元信息


def version_figures(v: dict) -> list[str]:
    """这一版拍的那张画布上有哪些图（面板的 `fileId`，去重、保持文档顺序）。

    **读时派生，不落盘**（ADR 0101 2026-10-24 修订）：版本里本来就存着整份文档，`fileId` 就是「哪张图」的唯一身份，
    所以旧节点也有，存储格式一个字节不变。隐藏的图也算在场。画布取不出来 → 空列表（不知道）。"""
    doc = v.get("doc")
    if not isinstance(doc, dict):
        return []
    if doc.get("schema") in (documents.SCHEMA_PROJECT, documents.SCHEMA_CHART_PROJECT):
        canvases = [c for c in doc.get("canvases", []) if isinstance(c, dict)]
        wanted = v.get("canvasId") or doc.get("activeCanvasId")
        source = next(
            (c for c in canvases if c.get("id") == wanted), canvases[0] if canvases else {}
        )
    else:
        source = doc
    objects = source.get("objects")
    out: list[str] = []
    for o in objects if isinstance(objects, list) else []:
        if not isinstance(o, dict) or o.get("type") != "panel":
            continue
        fid = o.get("fileId")
        if isinstance(fid, str) and fid and fid not in out:
            out.append(fid)
            if len(out) >= VERSION_FIGURES_MAX:
                break
    return out


def version_meta(v: dict) -> dict:
    doc = v.get("doc") or {}
    meta = {
        "id": v["id"],
        "name": v.get("name", ""),
        "ts": v.get("ts", 0),
        "auto": bool(v.get("auto")),
        # 时间线的类型标记（ADR 0101）：named / moment / auto / manual，判据只在 `version_kind`；前端不再从 auto + name 自己猜。
        "kind": version_kind(v),
        "named": is_named(v),
        "description": v.get("description", ""),
        "objects": len(projecthistory.doc_objects(doc)),
        "page": doc.get("page"),
    }
    if v.get("moment") in versionstore.MOMENTS:
        meta["moment"] = v["moment"]
    # 节点正文的 schema：2 = 单画布检查点；3 / 4 = 整份项目节点（版本链按它分派「只盖当前画布」还是「换整份项目」）。
    # **可读的正文一律发这个键**：schema 号不是整数时按正文骨架补 2（`objects`）或 3（`canvases`），否则前端的入口确认会
    # 把整份项目节点当成单画布节点问错后果。真正读不出来的节点（`doc` 为空 / `_damaged`）不发这个键——
    # 它恢复时会在取正文那一步明确失败，不会写到磁盘。
    schema = doc.get("schema") if isinstance(doc, dict) else None
    if type(schema) is int:
        meta["schema"] = schema
    elif isinstance(doc.get("canvases"), list):
        meta["schema"] = documents.SCHEMA_PROJECT
    elif isinstance(doc.get("objects"), list):
        meta["schema"] = documents.SCHEMA_FIGURE
    if v.get("_damaged"):  # 新存储里这一版的信封读不出来：只赔掉这一条（其余照常）
        meta["damaged"] = True
    # 检查点存的是**某一张画布**的内容，却按 documentId（= 整个项目）归档。不记下是哪一张，恢复时就只能往「当前激活的那张」上盖
    # ——在画布 B 上产生的检查点会把 B 的内容和名字盖到 A 头上（R-03）。旧检查点没有这两个字段：**不填默认值**。
    if v.get("canvasId"):
        meta["canvasId"] = v["canvasId"]
    if v.get("canvasName"):
        meta["canvasName"] = v["canvasName"]
    # 这一版画布上有哪些图（读时派生）：时间线按「当前这张图」分开靠它。没有图就不带这个键
    figures = version_figures(v)
    if figures:
        meta["figures"] = figures
    return meta


def index_meta(entry: dict) -> dict:
    """只靠索引条目（不读正文）的节点元信息：宿主的 `list` 用它，读 24 MB 的信封只为多几个计数划不来。

    与 `version_meta` 的区别：没有 `objects` / `page` / `schema` / `figures`（这几项要读正文）。"""
    meta = {
        "id": entry["id"],
        "name": entry.get("name", ""),
        "ts": entry.get("ts", 0),
        "auto": bool(entry.get("auto")),
        "kind": version_kind(entry),
        "named": is_named(entry),
        "description": entry.get("description", ""),
    }
    if entry.get("moment") in versionstore.MOMENTS:
        meta["moment"] = entry["moment"]
    if entry.get("canvasId"):
        meta["canvasId"] = entry["canvasId"]
    if entry.get("canvasName"):
        meta["canvasName"] = entry["canvasName"]
    return meta


# ------------------------------------------------------------------ 缩略图清理


def sweep_thumbs(vdir: Path, sid: str, kept_ids: set) -> None:
    """删掉**不属于任何留下来的节点**的缩略图（裁剪 / 删除之后）。

    按目录扫而不是按「这次删了谁」：进程在写完 JSON、删图之前被杀留下的孤儿图，下一次任何写入都会顺手清掉。
    失败只记日志——缩略图是附属物，删不掉不能让这次保存报错（JSON 已经原子写完了）。
    只认 `VERSION_ID_RE` 的名字，别的文件不碰。**连目录都列不出来也一样**（Codex #679）：本函数在时间线提交**之后**才调，
    此时抛出去就是「操作已经成功、接口却回 500」，而前端一重试就多建一个节点。"""
    d = Path(vdir) / THUMBS_DIRNAME / sid
    try:
        if not d.is_dir():
            return
        entries = list(d.iterdir())
    except OSError as exc:
        LOG.warning("版本缩略图目录列不出来（下次再清）: %s: %s", d, exc)
        return
    for f in entries:
        if f.stem in kept_ids or not versionstore.VERSION_ID_RE.match(f.stem):
            continue
        try:
            f.unlink()
        except OSError as exc:
            LOG.warning("版本缩略图删不掉（下次再试）: %s: %s", f, exc)


# ------------------------------------------------------------------ 时间线


def legacy_unreadable_mark(src: Path) -> dict:
    """列表响应里「旧历史读不出来但还在」的标记：只有文件名与大小，**不暴露绝对路径**。"""
    try:
        size = src.stat().st_size
    except OSError:
        size = None
    return {"name": src.name, "size": size}


class Timeline:
    """一份文档的版本时间线（端点用的统一接口；写方法只在版本锁内调用）。"""

    store = False

    def __init__(self, vdir: Path, sid: str, knobs: Knobs) -> None:
        self.vdir = Path(vdir)
        self.sid = sid  # 清洗过的文档名：旧文件 `<sid>.json`、新存储 `<sid>.vx/`
        self.knobs = knobs


class LegacyTimeline(Timeline):
    """尚未迁移的旧单文件：**只读**（读与迁移用同一套校验，迁移前后看到的历史一致）。"""

    store = False

    def __init__(self, vdir: Path, sid: str, knobs: Knobs, source: Path | None) -> None:
        super().__init__(vdir, sid, knobs)
        self.source = source
        self.versions: list[dict] = []
        self.unreadable: dict | None = None
        if self.source is not None:
            try:
                self.versions = versionstore.read_legacy_versions(self.source)
            except versionstore.LegacyUnreadable:
                # 旧文件在而读不出来（#264）：列表是空的，但告诉调用方「旧历史还在、可恢复」
                self.unreadable = legacy_unreadable_mark(self.source)

    def entries(self) -> list[dict]:
        return self.versions

    def full_list(self) -> list[dict]:
        return self.versions

    def get(self, vid: str) -> dict | None:
        return next((v for v in self.versions if v["id"] == vid), None)

    def legacy_unreadable(self) -> dict | None:
        return self.unreadable

    def budget(self) -> dict:
        limit = self.knobs.keep_bytes()
        try:
            size = self.source.stat().st_size if self.source is not None else 0
        except OSError:
            size = None
        # 整个文件都没超上限，命名节点就不可能超，不必把它们再序列化一遍（实测 24 MB、百来个命名节点时这一遍约 150 ms）。
        # 此时 `namedBytes` 缺席——「没量」不冒充「0」。
        if size is not None and size <= limit:
            return {"limit": limit, "namedOver": False}
        return budget_dict(
            sum(len(atomicio.dumps_json(v)) for v in self.versions if is_named(v)), limit
        )


class StoreTimeline(Timeline):
    """新存储 `<sid>.vx/`：每版一个信封 + 小索引；追加只写一个信封 + 索引。"""

    store = True

    def __init__(self, vdir: Path, sid: str, knobs: Knobs) -> None:
        super().__init__(vdir, sid, knobs)
        self._idx: dict | None = None  # 带正文的读（`full_list`）顺手留下的索引
        idx = versionstore.list_index(self.vdir, self.sid)
        if idx is None:  # `has_store` 与这里之间被别人清掉：当作空历史
            idx = {"entries": []}
        self.idx = idx

    def _policy(self) -> Callable[[list[dict], str | None], list[dict]]:
        return self.knobs.policy

    def entries(self) -> list[dict]:
        return [versionstore.public_entry(m) for m in self.idx["entries"]]

    def full_list(self) -> list[dict]:
        got = versionstore.read_all(self.vdir, self.sid)
        if got is None:
            return []
        self.idx, versions = got
        return versions

    def get(self, vid: str) -> dict | None:
        return versionstore.read(self.vdir, self.sid, vid)

    def last(self) -> dict | None:
        if not self.idx["entries"]:
            return None
        try:
            return self.get(self.idx["entries"][-1]["id"])
        except versionstore.EnvelopeCorrupt:
            return None  # 最近一版读不出来：不拿它去重，照常建新的

    def legacy_unreadable(self) -> dict | None:
        """索引里记着「迁移时旧文件读不出来」→ 给列表一个可恢复的标记（只有文件名与大小）。"""
        mark = self.idx.get("legacy_unreadable")
        if not isinstance(mark, dict):
            return None
        return {"name": mark.get("name"), "size": mark.get("size")}

    def budget(self) -> dict:
        limit = self.knobs.keep_bytes()
        metas = self.idx["entries"]
        if versionstore.legacy_file_size(metas) <= limit:
            return {"limit": limit, "namedOver": False}
        return budget_dict(sum(m["_legacy_bytes"] for m in metas if is_named(m)), limit)

    def _meta(self, vid: str) -> dict | None:
        return next((m for m in self.idx["entries"] if m.get("id") == vid), None)

    def entry_bytes(self, vid: str, changes: dict | None = None) -> int:
        meta = self._meta(vid)
        if not changes:
            return meta["_legacy_bytes"]
        new_entry = {**versionstore.public_entry(meta), **changes}
        return versionstore.legacy_size_with_entry(meta, new_entry)

    def named_bytes(self, *, replace: tuple[str, dict] | None = None, extra: dict | None = None):
        total = 0
        for meta in self.idx["entries"]:
            if replace is not None and meta.get("id") == replace[0]:
                entry = {**versionstore.public_entry(meta), **replace[1]}
                size = versionstore.legacy_size_with_entry(meta, entry)
            else:
                entry, size = meta, meta["_legacy_bytes"]
            if is_named(entry):
                total += size
        if extra is not None and is_named(extra):
            total += len(atomicio.dumps_json(extra))
        return total

    def _settle(self, committed: dict) -> None:
        """写完之后（写已经持久化）：用写操作交回的索引刷新，缩略图只留还在时间线上的节点。

        **不再读盘**：这一步在提交之后，额外读取失败（瞬时 I/O 错误）不能让请求报错——写已经落了，客户端一重试就多一个检查点。
        缩略图清理本身也只记日志。"""
        if "entries" in committed:
            self.idx = committed
        kept = {m.get("id") for m in self.idx["entries"]}
        try:
            if self.knobs.sweep is not None:
                self.knobs.sweep(kept)
            else:
                sweep_thumbs(self.vdir, self.sid, kept)
        except Exception:  # noqa: BLE001 —— 提交之后的收尾，失败只记日志
            LOG.warning("版本缩略图收尾失败（下次写入再清）", exc_info=True)

    def append(self, ver: dict) -> None:
        committed: dict = {}
        versionstore.append(
            self.vdir,
            self.sid,
            ver,
            now=int(self.knobs.clock().time()),
            policy=self._policy(),
            out_index=committed,
        )
        self._settle(committed)

    def update(self, vid: str, changes: dict) -> dict | None:
        before = self.get(vid)  # 提交之前取正文：改名不动正文，提交之后不必再读盘
        if before is None:
            return None
        committed: dict = {}
        entry = versionstore.update(
            self.vdir,
            self.sid,
            vid,
            changes,
            now=int(self.knobs.clock().time()),
            policy=self._policy(),
            out_index=committed,
        )
        if entry is None:
            return None
        self._settle(committed)
        return {**entry, "doc": before["doc"]}

    def delete(self, vid: str) -> bool:
        now = int(self.knobs.clock().time())
        committed: dict = {}
        if not versionstore.delete(self.vdir, self.sid, vid, now=now, out_index=committed):
            return False
        # 旧实现每次写入都过一遍策略；删除之后也过（最新一条换人、护着的一条变了）。
        # 删除已经提交：这一步失败只记日志，下一次写入会再过一遍策略
        try:
            versionstore.prune(self.vdir, self.sid, self._policy(), now=now, out_index=committed)
        except (OSError, versionstore.VersionStoreError, atomicio.AtomicWriteError):
            LOG.warning("删除之后的策略收尾失败（下次写入再过）", exc_info=True)
        self._settle(committed)
        return True


def open_timeline(
    vdir: Path, sid: str, knobs: Knobs, *, legacy_dir: Path | None = None
) -> Timeline:
    """读：新存储在 → 它是权威；否则旧单文件（含升级前 `layouts/_versions/` 里的那份）。不写盘。"""
    if versionstore.has_store(vdir, sid):
        return StoreTimeline(vdir, sid, knobs)
    return LegacyTimeline(vdir, sid, knobs, legacy_source(vdir, sid, legacy_dir))


def timeline_for_write(
    vdir: Path, sid: str, knobs: Knobs, *, legacy_dir: Path | None = None
) -> StoreTimeline:
    """写：**版本锁内**调用。旧文件迁进新存储（冻结，从不改）后返回新存储。

    * 没有新存储：整份迁移（崩在中途下次写入重跑，读侧在索引提交前一直以旧文件为权威）；
    * 已迁移而旧文件被回滚后的旧程序追加过：把迁移点之后新增的条目按 id 去重导入；
    * 旧文件读不出来（#264）：开一份空历史，旧文件原样留着，索引记着 `legacy_unreadable`。
      已有新存储时旧文件再坏也不动新存储。"""
    src = legacy_source(vdir, sid, legacy_dir)
    if src is not None:
        now = int(knobs.clock().time())
        try:
            versionstore.migrate_legacy(vdir, sid, src, now=now, policy=knobs.policy)
        except versionstore.LegacyUnreadable:
            versionstore.init_empty(vdir, sid, now=now, legacy_path=src)
    return StoreTimeline(vdir, sid, knobs)


# ------------------------------------------------------------------ 新建一个节点


def create_version(
    vdir: Path,
    sid: str,
    doc: dict,
    knobs: Knobs,
    *,
    name: str = "",
    named: bool = False,
    auto: bool = False,
    description: str = "",
    moment: str | None = None,
    canvas_id: str | None = None,
    canvas_name: str | None = None,
    legacy_dir: Path | None = None,
    prepare: Callable[[dict], None] | None = None,
) -> dict:
    """在时间线上新建一个节点（桌面 `POST /api/versions/<doc_id>` 与宿主 `tavotto_versions` 共用的整段事务）。

    **调用方已持版本锁**（`versions_lock`）。`doc` 已过 `documents.validate_document`。回：

    * `{"version": 元信息}`——写进去了；
    * `{"skipped": True, "version": 上一条的元信息}`——与上一条内容相同、按规则不记（普通自动检查点与打开 / 关闭 / 恢复前）。

    命名节点（ADR 0101）= 调用方明确说 `named` 且真给了名字；只给名字不说 `named` 的（「恢复前 10:32」这类程序起的名字）不算：
    名字是谁起的才是判据。名字过长、命名预算超限、未知关键时刻抛 `TimelineError`，磁盘零改动。
    `prepare(doc)` 在锁内、建节点之前调（桌面在这里冻结来源附件；schema 4 的 `chartSource` 必须随节点落盘）。"""
    given = str(name or "").strip()
    named = bool(named) and bool(given)
    refusal = name_refusal(given)
    if refusal is not None:
        raise refusal
    if moment is not None and moment not in versionstore.MOMENTS:
        raise TimelineError(
            "version_moment_invalid",
            f"未知的关键时刻: {moment}",
            status=400,
            params={"moment": str(moment)[:40]},
        )
    clock = knobs.clock()
    ver: dict = {
        "id": "",  # 在版本锁内取（`fresh_version_id`）：要对着锁内读到的现有节点核重名
        "name": given or clock.strftime("%m-%d %H:%M"),
        "ts": int(clock.time() * 1000),
        "auto": bool(auto),
        "named": named,
        "description": str(description or ""),
        "doc": doc,
    }
    if moment is not None:
        ver["moment"] = moment
    # 画布身份（R-03）：只在调用方真的给了的时候记；给了空串等于没给。
    if canvas_id:
        ver["canvasId"] = str(canvas_id)
    if canvas_name:
        ver["canvasName"] = str(canvas_name)
    if prepare is not None:
        prepare(doc)
    tl = timeline_for_write(vdir, sid, knobs, legacy_dir=legacy_dir)
    ver["id"] = fresh_version_id(tl.entries(), knobs.new_id)
    # 自动检查点与打开 / 关闭 / 恢复前若与最近一版内容相同则跳过（刷新 / 空转 / 反复开关不该刷版本）。
    # 导出 / 保存 / 写回**不跳过**：「导出成功」那一刻内容没变也是一件发生过的事，它的标记正是用户要找的东西（ADR 0101）。
    skippable = knobs.skippable or skippable_when_unchanged
    last = tl.last() if skippable(ver) else None
    if last is not None and same_as(last, ver) and covers(last, ver):
        return {"skipped": True, "version": version_meta(last)}
    if named:
        refusal = named_budget_refusal(tl.named_bytes(extra=ver), knobs.keep_bytes())
        if refusal is not None:
            raise refusal
    tl.append(ver)
    return {"version": version_meta(ver)}
