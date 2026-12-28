"""从零画一整张示意图：Pro 权限与宿主插件入口（ADR 0223 修订 2026-12-24）。

图由**调用方自己的模型**写成一段 SVG：桌面改图助手用用户连的模型（`changeplan`），宿主插件用宿主的模型（这里）。
落成画布对象的那一套只有一份（`svgdraw` → `vectoredit` 的 `draw_svg`），本模块只管三件事：

* **权限**：`licensed()` 是全产品唯一判「能不能从零画整张图」的地方（功能键 `mechanism-diagram`）。只拦画这一步：
  画好的是普通画布对象，怎么改、怎么导出都不看权限；免费的 `add`（示意图框、形状、箭头、文字、曲线）不受影响。
* **两步**：`propose` 只算不写（回预览与量出的毛病），`commit` 凭 `echo_digest` 写入。SVG 留在本进程内存里，
  修改时只传要换的几处（`edits`），写入时不用再传一遍。
* **没有排版也能画**：`propose` 对着一张空白页算，`commit` 才新建文件。"""

from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import (
    atomicio,
    brand,
    config,
    doclock,
    documents,
    drawlinks,
    drawstyle,
    drawtone,
    layoutannotate as la,
    layoutdir,
    license as engine_license,
    projectroot,
    prousage,
    svgdraw,
    vectoredit,
)

FEATURE = "mechanism-diagram"
#: 目前是 Pro 用户的超前体验（维护者 2026-12-24）。以后放开给所有人：只把这里改成 False，图标对所有人出现，宿主工具的拦截一起消失
EARLY_ACCESS = True
#: 新建排版缺省的页面（mm）；调用方可另给
NEW_PAGE = (180.0, 120.0)
PAGE_MIN_MM, PAGE_MAX_MM = 20.0, 1000.0
#: 还没有文件时的修订号
NEW_REVISION = "new"
MAX_KEYS, MAX_DRAFTS = 16, 8
PREVIEW_PX = 1600


@dataclass(frozen=True)
class _Draft:
    svg: str
    digest: str
    revision: str
    size: tuple[float, float]


@dataclass(frozen=True)
class _History:
    # 尺寸可以在索取写法时给出。仅索取写法不能成为一次可提交或可修改的绘制。
    size: tuple[float, float] | None = None
    drafts: tuple[_Draft, ...] = ()


_LOCK = threading.Lock()
_DRAFTS: dict[tuple, _History] = {}


class DrawError(Exception):
    def __init__(self, code: str, message: str, **detail):
        super().__init__(message)
        self.code, self.message, self.detail = code, message, detail


def licensed() -> bool:
    return not EARLY_ACCESS or engine_license.has(FEATURE)


def access() -> str:
    """能力接口给界面的那一格：`early_access`（要 Pro、带标记）/ `open`（人人可用）。有没有授权由界面读授权状态。"""
    return "early_access" if EARLY_ACCESS else "open"


def pro_required_result(locale: str | None = "zh") -> dict:
    """没有授权时的结构化结果（不是错误、什么都没写）：工具层 `_pro_required` 原样转给 Agent。"""
    en = locale == "en"
    return {
        "ok": False,
        "code": "pro_required",
        "feature": FEATURE,
        "message": (
            f"Drawing a whole diagram from scratch is a {brand.PRO_NAME} feature; "
            "adding arrows, text, shapes and frames, and editing existing objects remain free."
            if en
            else f"从零绘制整张机理图是 {brand.PRO_NAME} 功能；添加箭头、文字、形状与示意图框，以及修改已有对象仍然免费。"
        ),
        "learn_more": {
            "label": f"Learn about {brand.PRO_NAME}" if en else f"了解 {brand.PRO_NAME}",
            "url": brand.premium_page_url(locale),
        },
    }


# ------------------------------------------------------------------ 排版
def layout_name(name: object) -> str:
    """新排版的文件名：收不下的字换成下划线（与保存同一条规则）。"""
    said = re.sub(r"[^\w\-一-鿿]+", "_", name.strip()).strip("_") if isinstance(name, str) else ""
    if not said or not documents.is_user_document_stem(said):
        raise DrawError("bad_layout_name", "给这份排版起一个名字（文字、数字、横线或下划线）。")
    return said


def _page_of(page_mm: object) -> dict:
    if page_mm is None:
        return {"w": NEW_PAGE[0], "h": NEW_PAGE[1]}
    ok = (
        isinstance(page_mm, (list, tuple))
        and len(page_mm) == 2
        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in page_mm)
        and all(PAGE_MIN_MM <= v <= PAGE_MAX_MM for v in page_mm)
    )
    if not ok:
        raise DrawError(
            "bad_page",
            f"page_mm 写成 [宽, 高]，单位毫米，每边 {PAGE_MIN_MM:g}–{PAGE_MAX_MM:g}。",
        )
    return {"w": float(page_mm[0]), "h": float(page_mm[1])}


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(4)}"


def _blank(name: str, page: dict) -> dict:
    """与桌面新建的空白项目同一个形状（`web/src/types/document.ts::emptyProject`）。"""
    now = int(time.time() * 1000)
    cid = _new_id("c")
    return {
        "schema": documents.SCHEMA_PROJECT,
        "project": {"id": _new_id("p"), "name": name},
        "canvases": [{"id": cid, "name": "Figure 1", "page": page, "objects": [], "guides": []}],
        "activeCanvasId": cid,
        "textBoxCentering": "glyph",
        "createdAt": now,
        "updatedAt": now,
    }


def _open(project: str | Path, name: object, canvas_id: str | None, page_mm: object) -> tuple:
    """→ `(排版名, 修订号, 画布)`；没有这份排版 = 一张空白页（不写盘）。"""
    try:
        lay = la.open_layout(project, name if isinstance(name, str) else "")
    except la.LayoutError as exc:
        if exc.code != "layout_not_found" or canvas_id is not None:
            raise
    else:
        return lay.name, lay.revision, la._canvas(lay.doc, canvas_id)  # noqa: SLF001
    said = layout_name(name)
    if said != name:  # 收拾过的名字可能正好是已有的那份
        try:
            lay = la.open_layout(project, said)
        except la.LayoutError as exc:
            if exc.code != "layout_not_found":
                raise
        else:
            return lay.name, lay.revision, la._canvas(lay.doc, None)  # noqa: SLF001
    la.layout_target(project, said)  # 越界、链接照常拒
    return said, NEW_REVISION, _blank(said, _page_of(page_mm))["canvases"][0]


def _create(project: str | Path, name: str, page: dict) -> str:
    """新建一份空白排版 → 修订号。出方案以后有人先建了同名的就不写。"""
    path = la.layout_target(project, name)
    projectroot.mkdirs(config.project_store_dir(Path(project)))
    with doclock.document_lock(path):
        if layoutdir.locate(path.parent, path.stem).read_path is not None:
            raise la.LayoutError("layout_changed")
        doc = documents.validate_document(_blank(name, page))
        data = atomicio.dumps_json(doc, indent=1)
        la._write_current(path, data)  # noqa: SLF001
    return atomicio.revision_of(data)


# ------------------------------------------------------------------ 草稿（只在内存里）
def _key(project: str | Path, name: str, revision: str, canvas: dict) -> tuple:
    # 新排版每次准备的空白页 id 都不同。已有页面按自己的 id 找稿，即使名字恰好叫 new。
    return (str(project), name, None if revision == NEW_REVISION else canvas["id"])


def _history(key: tuple) -> _History:
    # 续改所用的 SVG 与页面必须取自同一份快照。不带锁测量、渲染或写盘。
    with _LOCK:
        return _DRAFTS.get(key, _History())


def _remember(key: tuple, size: tuple[float, float], draft: _Draft | None = None) -> None:
    with _LOCK:
        rows = _DRAFTS.pop(key, _History()).drafts
        if draft is not None:
            rows = (*rows, draft)[-MAX_DRAFTS:]
        _DRAFTS[key] = _History(size, rows)
        while len(_DRAFTS) > MAX_KEYS:
            _DRAFTS.pop(next(iter(_DRAFTS)))


def _selected(key: tuple, digest: str, revision: str, current: str) -> _Draft:
    # 错误稿可续改但不能写。选旧预览时使用当时的尺寸，不能套用当前页。
    if digest:
        matches = [d for d in _history(key).drafts if d.digest == digest]
        for d in reversed(matches):
            if d.revision == revision:
                return d
        if matches:
            # 不能拿新取的修订号配旧预览。已写入的 SVG 仍可续改，必须重新看方案。
            raise la.LayoutError("layout_changed", revision=current)
    raise DrawError("draft_missing", "这一版已经不在了，请用 svg 重新出一次方案再写入。")


def reset_for_tests() -> None:
    with _LOCK:
        _DRAFTS.clear()


# ------------------------------------------------------------------ 写法说明
def guide(canvas: dict) -> dict:
    """给宿主模型的写法说明 + 页面大小 + 已经有东西的地方。"""
    page = la._page(canvas)  # noqa: SLF001
    taken = [
        {
            "type": o.get("type"),
            "name": str(o.get("name") or o.get("text") or "")[:40],
            "box_mm": [round(float(o[k]), 1) for k in ("x", "y", "w", "h")],
        }
        for o in canvas.get("objects") or []
        if isinstance(o, dict)
        and not o.get("hidden")
        and all(isinstance(o.get(k), (int, float)) for k in ("x", "y", "w", "h"))
    ]
    return {
        "page_mm": [page["w"], page["h"]],
        "writing_rules": svgdraw.writing_rules(page),
        "occupied": taken[:60],
        "occupied_total": len(taken),
    }


# ------------------------------------------------------------------ 两步
def _svg_of(history: _History, svg: object, edits: object) -> tuple[str, list[int]]:
    """这一版的 SVG + 没对上的 `edits` 序号。"""
    if svg is not None:
        if not isinstance(svg, str):
            raise DrawError("bad_svg", "svg 要写成一段文本。")
        if edits is not None:
            raise DrawError("bad_arguments", "svg 与 edits 只传一个。")
        return svg, []
    if not isinstance(edits, list) or not edits:
        raise DrawError("bad_edits", "edits 写成 [{old, new}, …]。")
    if not history.drafts:
        raise DrawError("draft_missing", "没有可以修改的上一版，请用 svg 传完整的一段。")
    text, missed = history.drafts[-1].svg, []
    for n, e in enumerate(edits):
        now = svgdraw.apply_edits(text, [e])
        same = isinstance(e, dict) and e.get("old") == e.get("new")
        if now == text and not same:
            missed.append(n)
        text = now
    if len(missed) == len(edits):
        raise DrawError(
            "edits_missed",
            "一处也没对上：old 要从上一版 SVG 里逐字抄，并且在全文只出现一次。",
        )
    return text, missed


def propose(
    project: str | Path,
    name: object,
    measure,
    *,
    svg: object = None,
    edits: object = None,
    canvas_id: str | None = None,
    page_mm: object = None,
    preview_pdfs: dict[str, str] | None = None,
) -> dict:
    """不写盘。`svg` / `edits` 都没给 = 只回写法说明（`guide`）。没有授权回 `pro_required`。"""
    if not licensed():
        return pro_required_result()
    said, revision, canvas = _open(project, name, canvas_id, page_mm)
    key = _key(project, said, revision, canvas)
    history = _history(key)
    if revision == NEW_REVISION and page_mm is None and history.size is not None:
        canvas = {**canvas, "page": _page_of(history.size)}
    page = la._page(canvas)  # noqa: SLF001
    size = page["w"], page["h"]
    head = {
        "page_mm": list(size),
        "layout": said,
        "canvas_id": canvas.get("id") if revision != NEW_REVISION else None,
        "new_layout": revision == NEW_REVISION,
        "base_revision": revision,
    }
    if svg is None and edits is None:
        if revision == NEW_REVISION and page_mm is not None:
            _remember(key, size)
        return {"ok": True, **head, "guide": guide(canvas)}
    text, missed = _svg_of(history, svg, edits)
    ops = [{"op": "draw_svg", "svg": text}]
    plan = vectoredit.propose_drawing(canvas, ops, measure)
    if not plan["ok"]:
        # 坏的那一版也留着：多半只差一处标签，下一轮用 `edits` 改就行
        _remember(key, size, _Draft(text, "", revision, size))
        why = next((e.get("detail") for e in plan["errors"] if e.get("detail")), None)
        return {**head, "ok": False, "errors": plan["errors"], "why": why, "edits_missed": missed}
    _remember(key, size, _Draft(text, plan["echo_digest"], revision, size))
    if canvas.get("objects"):  # 预览里要看得见页面上已有的子图：量一次就有它们的 PDF
        la.measure_panels(canvas, None, measure)
    after = {**canvas, "objects": plan["objects"]}
    shot = la.preview(
        after,
        [],
        preview_pdfs or {},
        width_px=PREVIEW_PX,
        focus=[{"x": 0, "y": 0, "w": page["w"], "h": page["h"]}],
    )
    links = svgdraw.links(text, page)
    names = [n for o in plan["changed"] for n in list((o.get("groupNames") or {}).values())]
    return {
        **head,
        "ok": True,
        "echo_digest": plan["echo_digest"],
        "echo": plan["echo"],
        "objects_added": len(plan["changed"]),
        "parts": list(dict.fromkeys(names))[:40],
        "findings": svgdraw.findings(plan["changed"], page, behind=canvas.get("objects"))
        + drawlinks.problems(links)
        + drawstyle.feedback(plan["changed"])
        + drawtone.notes(text),
        "links": links,
        "edits_missed": missed,
        "preview": shot,
    }


def commit(
    project: str | Path,
    name: object,
    measure,
    *,
    base_revision: str,
    echo_digest: str,
    canvas_id: str | None = None,
) -> dict:
    """把 `echo_digest` 那一版写进排版（没有就新建）。重算、重核；期间排版被改过就拒绝。"""
    if not licensed():
        return pro_required_result()
    t0 = time.monotonic()
    said = name
    if base_revision == NEW_REVISION:
        said = layout_name(name)
        key = _key(project, said, NEW_REVISION, {})
        current = NEW_REVISION
    else:
        lay = la.open_layout(project, name if isinstance(name, str) else "")
        key = _key(project, lay.name, lay.revision, la._canvas(lay.doc, canvas_id))  # noqa: SLF001
        current = lay.revision
    draft = _selected(key, echo_digest, base_revision, current)
    if base_revision == NEW_REVISION:
        base_revision, canvas_id = _create(project, said, _page_of(draft.size)), None
    out = vectoredit.commit(
        project,
        said,
        [{"op": "draw_svg", "svg": draft.svg}],
        measure,
        base_revision=base_revision,
        echo_digest_seen=echo_digest,
        canvas_id=canvas_id,
        whole=True,
    )
    if out.get("written"):
        lay = la.open_layout(project, said)  # 写进去以后还能接着用 `edits` 改这一版（先撤销再写）
        key = _key(project, said, lay.revision, la._canvas(lay.doc, canvas_id))  # noqa: SLF001
        _remember(key, draft.size, draft)
        prousage.note(
            "mechanism_diagram", ok=True, seconds=time.monotonic() - t0, project=str(project)
        )
    return {**out, "ok": bool(out.get("written")), "layout": said}
