"""宿主插件的版本时间线（ADR 0248 第 4 期，工具 `tavotto_versions`：`mode = save | list | restore`）。

**同一份存储、同一条写入**：存的是桌面的版本时间线（`<项目>/tavottofile/versions/<docId>.vx/`，⌘S 命名版本、自动检查点、
关键时刻都在里面），写入经 `versiontimeline.create_version`（桌面端点同一段事务：命名预算、内容相同跳过、裁剪策略、迁移），
不另起一套存储或格式。**排版 ↔ 时间线**靠排版目录清单里记的 docId（`layoutdir` 的 `package_manifest.json`，桌面自动保存写进去的）；
清单里没有 docId（桌面从没打开 / 保存过这份排版）就没有它的时间线：`save` / `restore` 拒绝并说清怎么办，`list` 回空。

三个动作：

* `save`：把排版文件**此刻的整份内容**存成一个命名版本（与桌面 ⌘S 同样「给这一版起名字」：命名节点永不被自动清理，占满预算时拒绝）。
  记的是磁盘上的那份：桌面窗口里还没自动写进文件的编辑不在其中。节点是整份项目（schema 3 / 4，与桌面「恢复前」的整份项目备份同形），
  不重新冻结来源附件（排版文件落盘时已冻结，节点里的引用与之相同）。
* `list`：节点清单（新到旧），只读索引、不读信封正文。
* `restore`：**两步确认**（写入项目状态）。第一步只出预览：会恢复到哪一版、改哪些（画布 / 对象数 / 图的增减）、当前内容会怎么处理（先存成
  「恢复前」节点）、桌面窗口里没保存的编辑怎么办；回 `echo_digest` 与 `base_revision`。第二步带 `explicit_confirm` + 同一个摘要才执行：
  先把当前内容存成「恢复前」关键时刻节点（**存不下来就不恢复**，ADR 0101），再换进那一版；撤销副本与标注 / 矢量编辑同一套
  （`layoutannotate.write_document` / `undo`），回 `undo_token`。恢复之后撤回也可以直接恢复「恢复前」那个节点。

节点形状与恢复规则与桌面 `restoreNode` 同源：schema 3 / 4 = 整份项目换进来；schema 2 = 单画布节点，只盖它自己记的那张画布
（`canvasId`；画布已不在时由调用方指定 `canvas_id`，不替用户猜）。画布配方 `apply_canvas_version` 与前端
`canvasVersionRecipe.applyCanvasVersion` 是严格同源对（`CANVAS_VERSION_KEYS` ↔ `OPTIONAL_KEYS`，`tests/test_versionhost.py` 对拍）；
前端恢复时多做的一步（旧面板的 figureFrame 迁移）这里不做：桌面打开这份排版时会照常迁移。

不碰 Flask、不起 worker；纯标准库 + 引擎。**锁序**：版本锁（`<docId>.versions`）与排版文件锁各自只在自己的段里取、不嵌套
（锁不可重入，两把可能落在同一条带）；两段之间排版被别人改了，由修订号核对拒绝。
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from pathlib import Path

from tavotto.engine import brand

from . import (
    atomicio,
    config,
    documentformat,
    documents,
    layoutannotate as la,
    layoutdir,
    layoutsession,
    projecthistory,
    versionstore,
    versiontimeline as vt,
)

MODES = ("save", "list", "restore")
__all__ = [
    "CANVAS_VERSION_KEYS",
    "CODE_CONFIRM",
    "ERROR_CODES",
    "MODES",
    "STATUS_CONFIRM",
    "VersionHostError",
    "apply_canvas_version",
    "list_versions",
    "plan_restore",
    "preview_reply",
    "restore",
    "save",
]

#: `list` 缺省 / 最多回几条
LIST_DEFAULT = 20
LIST_MAX = 100
#: 预览里列图名 / 画布名最多几个、每个最多几个字（体积）
PREVIEW_ITEMS = 8
PREVIEW_NAME_CHARS = 60

#: 单画布节点（schema 2）里除了 name / page / objects / guides 之外**存下的每一个**可选字段。恢复时逐个照节点写回：节点里有 → 拷进来；
#: 节点里没有 → 当前画布上的也去掉。与前端 `canvasVersionRecipe.OPTIONAL_KEYS` 严格同源（`tests/test_versionhost.py` 解析那个文件对拍）。
CANVAS_VERSION_KEYS = (
    "layoutGroups",
    "profile",
    "style",
    "framePad",
    "framePadTight",
    "quickLayout",
    "colorKeys",
    "paletteOwned",
    "styleTokens",
    "pageView",
)

#: 错误码闭集（工具层照抄给 Agent；`BridgeError.code` 同名）。版本时间线自己的码（`named_budget_exceeded`、
#: `version_name_too_long`……）来自 `versiontimeline.TimelineError`；排版读写的码来自 `layoutannotate.ERROR_CODES`。
ERROR_CODES = (
    "version_timeline_missing",
    "version_not_found",
    "version_damaged",
    "version_unsupported",
    "versions_unreadable",
    "name_required",
    "restore_canvas_missing",
    "restore_unrestorable",
    "bad_arguments",
)


class VersionHostError(Exception):
    """宿主版本工具的拒绝。`code` 稳定；`detail` 进回包（不含绝对路径）。"""

    def __init__(self, code: str, **detail: object) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


# ------------------------------------------------------------------ 定位


class _Ref:
    """一份排版在时间线上的位置：版本目录、文档名（sid）、旧位置目录。`doc_id` 为空 = 它还没有时间线。"""

    def __init__(self, project: str, layout: str, vdir: Path, doc_id: str | None) -> None:
        self.project = project
        self.layout = layout
        self.vdir = vdir
        self.doc_id = doc_id
        self.sid = vt.sid_of(doc_id) if doc_id else None

    def require(self) -> str:
        if self.sid is None:
            raise VersionHostError("version_timeline_missing")
        return self.sid


def _legacy_dir() -> Path:
    """升级前的版本目录（数据目录 `layouts/_versions/`）：项目里还没有这份文档的版本文件时继续可见。"""
    return config.data_dir() / "layouts" / documents.VERSIONS_DIRNAME


def _locate(project: str, layout: str, *, create: bool = False) -> _Ref:
    la.layout_target(project, layout)  # 名字 / 越界判据与排版读写同一份（`LayoutError`）
    store = config.project_store_dir(Path(project))
    try:
        loc = layoutdir.locate(store, layout)
        vdir = documentformat.versions_dir(store, _legacy_dir(), create=create)
    except (layoutdir.LayoutDirError, documents.DocumentError) as exc:
        raise la.LayoutError("layout_outside_project") from exc
    doc_id = (loc.manifest or {}).get("doc_id")
    return _Ref(str(project), layout, vdir, doc_id if layoutsession.valid_doc_id(doc_id) else None)


def _open(ref: _Ref) -> vt.Timeline:
    try:
        return vt.open_timeline(ref.vdir, ref.require(), vt.Knobs(), legacy_dir=_legacy_dir())
    except versionstore.IndexUnreadable as exc:
        raise VersionHostError("versions_unreadable") from exc


def _timeline_error(exc: vt.TimelineError) -> VersionHostError:
    return VersionHostError(exc.code, message=exc.message, **exc.params, **exc.extra)


# ------------------------------------------------------------------ save


def save(
    project: str, layout: str, *, name: str, description: str = "", canvas_id: str | None = None
) -> dict:
    """把排版文件此刻的整份内容存成一个命名版本。回 `{version, revision, budget}`。"""
    given = str(name or "").strip()
    if not given:
        raise VersionHostError("name_required")
    _locate(project, layout).require()  # 没有时间线就拒绝，不先建目录
    ref = _locate(project, layout, create=True)
    sid = ref.require()
    lay = la.open_layout(project, layout)
    doc = _checkpoint_doc(lay.doc)
    canvas = la._canvas(lay.doc, canvas_id)  # noqa: SLF001 — 与排版读写选「当前画布」同一个函数
    try:
        with vt.versions_lock(ref.vdir, sid):
            out = vt.create_version(
                ref.vdir,
                sid,
                doc,
                vt.Knobs(),
                name=given,
                named=True,
                auto=False,
                description=description,
                canvas_id=canvas.get("id"),
                canvas_name=canvas.get("name"),
                legacy_dir=_legacy_dir(),
            )
            budget = vt.open_timeline(ref.vdir, sid, vt.Knobs()).budget()
    except vt.TimelineError as exc:
        raise _timeline_error(exc) from exc
    except versionstore.IndexUnreadable as exc:
        raise VersionHostError("versions_unreadable") from exc
    return {"version": out["version"], "revision": lay.revision, "budget": budget}


def _checkpoint_doc(doc: dict) -> dict:
    """排版文档 → 版本节点正文（与桌面 `POST /api/versions` 同一道准入：`validate_document(require_sources=False)`）。"""
    try:
        return documents.validate_document(copy.deepcopy(doc), require_sources=False)
    except documents.DocumentError as exc:
        raise la.LayoutError("layout_unreadable") from exc


# ------------------------------------------------------------------ list


def list_versions(
    project: str, layout: str, *, limit: int | None = None, kind: str | None = None
) -> dict:
    """节点清单（新到旧）。只读索引：不带对象数 / 图名（那要读信封正文，`restore` 的预览里有）。"""
    if kind is not None and kind not in ("named", "moment", "auto", "manual"):
        raise VersionHostError("bad_arguments", field="kind")
    cap = LIST_DEFAULT if limit is None else max(1, min(int(limit), LIST_MAX))
    lay = la.open_layout(project, layout)
    ref = _locate(project, layout)
    out: dict = {"revision": lay.revision, "versions": [], "total": 0, "returned": 0}
    if ref.sid is None:
        out["timeline"] = "none"
        return out
    tl = _open(ref)
    metas = [vt.index_meta(e) for e in tl.entries()]
    if kind is not None:
        metas = [m for m in metas if m["kind"] == kind]
    metas.reverse()
    out.update(
        {
            "timeline": "ready",
            "total": len(metas),
            "returned": min(cap, len(metas)),
            "versions": metas[:cap],
            "budget": tl.budget(),
        }
    )
    if tl.legacy_unreadable() is not None:
        out["legacy_unreadable"] = tl.legacy_unreadable()
    return out


# ------------------------------------------------------------------ restore（画布配方 / 预览）


def apply_canvas_version(canvas: dict, version: dict) -> None:
    """把一张画布整份换成单画布节点（schema 2）那一版。与前端 `applyCanvasVersion` 严格同源（见模块头）：节点里有的键拷进来，
    没有的键从当前画布上去掉（空数组的 `layoutGroups` / `framePadTight` 与缺席同义）。"""
    for key in ("name", "page", "objects", "guides"):
        if key in version and version[key] is not None:
            canvas[key] = copy.deepcopy(version[key])
        else:
            canvas.pop(key, None)
    for key in CANVAS_VERSION_KEYS:
        value = version.get(key)
        if value is None or (isinstance(value, list) and not value):
            canvas.pop(key, None)
        else:
            canvas[key] = copy.deepcopy(value)


def _panel_ids(doc_or_canvas: dict) -> list[str]:
    seen: list[str] = []
    for o in projecthistory.doc_objects(doc_or_canvas):
        fid = o.get("fileId")
        if o.get("type") == "panel" and isinstance(fid, str) and fid and fid not in seen:
            seen.append(fid)
    return seen


def _clip(text: object) -> str:
    s = str(text or "")
    return s if len(s) <= PREVIEW_NAME_CHARS else s[: PREVIEW_NAME_CHARS - 1] + "…"


def _canvases(doc: dict) -> list[dict]:
    return [c for c in doc.get("canvases", []) if isinstance(c, dict)]


def _after_doc(current: dict, node_doc: dict, canvas_id: str | None) -> tuple[dict, dict]:
    """恢复后的整份排版文档 + 一句话说明范围 `{scope, canvas?}`。不改 `current`。"""
    schema = node_doc.get("schema")
    if schema in (documents.SCHEMA_PROJECT, documents.SCHEMA_CHART_PROJECT):
        if documents.requires_unsupported(node_doc):
            raise VersionHostError("restore_unrestorable", reason="requires_unsupported")
        return copy.deepcopy(node_doc), {"scope": "project"}
    if schema == documents.SCHEMA_FIGURE and isinstance(node_doc.get("objects"), list):
        after = copy.deepcopy(current)
        wanted = canvas_id
        target = next((c for c in _canvases(after) if c.get("id") == wanted), None)
        if target is None:
            raise VersionHostError(
                "restore_canvas_missing",
                canvas_id=wanted,
                canvases=[
                    {"id": c.get("id"), "name": _clip(c.get("name"))}
                    for c in _canvases(current)[:PREVIEW_ITEMS]
                ],
            )
        apply_canvas_version(target, node_doc)
        return after, {
            "scope": "canvas",
            "canvas": {"id": target.get("id"), "name": _clip(target.get("name"))},
        }
    raise VersionHostError("version_unsupported", schema=schema if type(schema) is int else None)


def _summary(current: dict, after: dict, scope: dict) -> dict:
    """预览里的「改了什么」：对象数、图的增减、画布的增减。名字都截短、条数有界。"""
    cur_figs, new_figs = _panel_ids(current), _panel_ids(after)
    out: dict = {
        "scope": scope["scope"],
        "objects": {
            "now": len(projecthistory.doc_objects(current)),
            "after": len(projecthistory.doc_objects(after)),
        },
        "figures_removed": [_clip(f) for f in cur_figs if f not in new_figs][:PREVIEW_ITEMS],
        "figures_added": [_clip(f) for f in new_figs if f not in cur_figs][:PREVIEW_ITEMS],
    }
    if "canvas" in scope:
        out["canvas"] = scope["canvas"]
    else:
        before = {c.get("id"): c for c in _canvases(current)}
        later = {c.get("id"): c for c in _canvases(after)}
        out["canvases"] = {"now": len(before), "after": len(later)}
        out["canvases_removed"] = [
            _clip(c.get("name")) for i, c in before.items() if i not in later
        ][:PREVIEW_ITEMS]
        out["canvases_added"] = [_clip(c.get("name")) for i, c in later.items() if i not in before][
            :PREVIEW_ITEMS
        ]
    return out


def _digest(version_id: str, after: dict, revision: str, canvas_id: str | None) -> str:
    """预览的摘要：版本 + 恢复后的内容 + 当前排版的修订号 + 目标画布。第二步重算对不上 = 要恢复的不是用户看过的那份。"""
    blob = json.dumps(
        {
            "v": version_id,
            "after": atomicio.revision_of(atomicio.dumps_json(after)),
            "rev": revision,
            "canvas": canvas_id,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _read_node(ref: _Ref, version_id: object) -> dict:
    if not isinstance(version_id, str) or not versionstore.VERSION_ID_RE.match(version_id):
        raise VersionHostError("version_not_found")
    tl = _open(ref)
    try:
        node = tl.get(version_id)
    except versionstore.EnvelopeCorrupt as exc:
        raise VersionHostError("version_damaged") from exc
    if node is None:
        raise VersionHostError("version_not_found")
    if node.get("_damaged") or not isinstance(node.get("doc"), dict) or not node["doc"]:
        raise VersionHostError("version_damaged")
    return node


def plan_restore(
    project: str, layout: str, version_id: str, *, canvas_id: str | None = None
) -> dict:
    """第一步：只出预览，不写任何东西。"""
    ref = _locate(project, layout)
    ref.require()
    lay = la.open_layout(project, layout)
    node = _read_node(ref, version_id)
    target_canvas = canvas_id or node.get("canvasId")
    after, scope = _after_doc(lay.doc, node["doc"], target_canvas)
    return {
        "version": {**vt.index_meta(node), "schema": node["doc"].get("schema")},
        "change": _summary(lay.doc, after, scope),
        "base_revision": lay.revision,
        "echo_digest": _digest(
            version_id, after, lay.revision, target_canvas if scope["scope"] == "canvas" else None
        ),
        "canvas_id": target_canvas if scope["scope"] == "canvas" else None,
        # 当前内容怎么办：恢复前先存成「恢复前」关键时刻节点（存不下来就不恢复）；恢复之后还能 undo_token 一步退回
        "before_restore": "saved_first",
    }


#: 两步确认第一步的状态 / 码（宿主按 `status` 判断「还没执行」；码进用量统计的「需要输入」桶）
STATUS_CONFIRM = "needs_confirmation"
CODE_CONFIRM = "version_restore_confirmation_required"


def _when(ts: object) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts) / 1000))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def preview_reply(plan: dict, layout: str) -> dict:
    """第一步的回包（还没执行）：预览 + 一句话问题 + 摘要。`confirm_with` 由工具层补（它知道调用方传的项目路径写法）。

    **用户可见文案（草稿，待维护者定稿）**：问句与选项。"""
    v, ch = plan["version"], plan["change"]
    objs = ch["objects"]
    scope = (
        f"只盖画布「{ch['canvas']['name']}」" if ch["scope"] == "canvas" else "换成那一版的整份排版"
    )
    figs = ""
    if ch["figures_removed"] or ch["figures_added"]:
        figs = f"，去掉 {len(ch['figures_removed'])} 张图、加回 {len(ch['figures_added'])} 张图"
    question = (
        f"要把「{layout}」恢复到版本「{v['name']}」（{_when(v['ts'])}）吗？{scope}"
        f"（对象 {objs['now']} → {objs['after']}{figs}）。"
        "恢复前会自动保存当前内容为「恢复前」版本，恢复后可一步撤销。"
        f"{brand.PRODUCT_NAME} 窗口中尚未保存的改动不包含在内，窗口保存时会提示你选择保留哪一份。"
    )
    return {
        "status": STATUS_CONFIRM,
        "code": CODE_CONFIRM,
        "executed": False,
        "preview": plan,
        "next": {
            "action": "ask_user",
            "question": question,
            "options": ["恢复到这一版", "暂不恢复"],
        },
        "how": "用户同意后，用同一个 version_id 带 base_revision、echo_digest 与 explicit_confirm=true 再调一次才会执行；"
        "排版在这期间被改过会被拒绝并要求重新预览。用户不同意就不要恢复，也不要替用户点头。",
    }


def restore(
    project: str,
    layout: str,
    version_id: str,
    *,
    base_revision: str,
    echo_digest: str,
    canvas_id: str | None = None,
) -> dict:
    """第二步：摘要与修订号都对得上才执行。先存「恢复前」节点，再换进那一版。"""
    ref = _locate(project, layout)
    sid = ref.require()
    lay = la.open_layout(project, layout)
    if lay.revision != base_revision:
        raise la.LayoutError("layout_changed", revision=lay.revision)
    node = _read_node(ref, version_id)
    target_canvas = canvas_id or node.get("canvasId")
    after, scope = _after_doc(lay.doc, node["doc"], target_canvas)
    # 整份排版恢复与画布参数无关：摘要不含它，预览回的 confirm_with 才能原样重放（M-17）
    digest_canvas = target_canvas if scope["scope"] == "canvas" else None
    if _digest(version_id, after, lay.revision, digest_canvas) != echo_digest:
        raise la.LayoutError("echo_mismatch")
    try:
        documents.validate_document(copy.deepcopy(after))
    except documents.DocumentError as exc:
        raise VersionHostError("restore_unrestorable", reason=exc.code) from exc
    current = _checkpoint_doc(lay.doc)
    active = la._canvas(lay.doc, None)  # noqa: SLF001
    when = time.strftime("%H:%M")
    # 1. 当前内容先存成「恢复前」关键时刻节点：存不下来就一个字节不写（ADR 0101：它是这次恢复能被撤销的保证）
    try:
        with vt.versions_lock(ref.vdir, sid):
            backup = vt.create_version(
                ref.vdir,
                sid,
                current,
                vt.Knobs(),
                name=f"恢复前 {when}",
                named=False,
                auto=True,
                moment="before_restore",
                canvas_id=active.get("id"),
                canvas_name=active.get("name"),
                legacy_dir=_legacy_dir(),
            )
    except vt.TimelineError as exc:
        raise _timeline_error(exc) from exc
    except versionstore.IndexUnreadable as exc:
        raise VersionHostError("versions_unreadable") from exc
    # 2. 换进那一版（排版文件锁段内再核修订号：两步之间被改过就拒绝，`before_restore` 节点照留，它只是当时那份的快照）
    revision, token = la.write_document(project, layout, lay, lambda _doc: after)
    return {
        "revision": revision,
        "undo_token": token,
        "version": vt.index_meta(node),
        # 恢复前的那一版（与上一个节点内容相同时顶替它：`unchanged_reused`）；想退回就恢复它，或用 `undo_token`
        "before_restore": _brief(backup["version"]),
        "before_restore_reused": bool(backup.get("skipped")),
        "scope": scope["scope"],
    }


def _brief(meta: dict) -> dict:
    return {k: meta[k] for k in ("id", "name", "ts", "kind") if k in meta}
