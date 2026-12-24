"""往项目里的一份排版上加矢量标注（ADR 0208 第 2 期）：读场景 → 方案（求解 + 核对 + 复述）→ 写入 → 一步撤销。

插件（无头）与以后的改图助手共用这一份；插件只翻译（`codex-plugin/mcp/tavotto_mcp/bridge.py`）。

* **读**：只读当前项目 `tavottofile/<名>.json`（落盘路径判据与 `app._project_layout_target` 一致：收纳目录本身
  或这份文件是符号链接一律拒）。认 schema 3 / 4 的项目文档（画布结构相同）。
* **量**：每张子图的真值来自它这一次导出绘制（`export(..., data_points=…)`，第 1 期修订 1）。量由调用方注入
  （`measure(panel, requests) -> {"draw_manifest", "data_points"}`，插件经它自己的会话池）；量不了的子图
  （没有脚本的素材、缺数据、要输入……）只给外框，数据 / 元素锚点回 `anchor_unresolvable`，**一张失败不拖垮整份场景**。
* **方案**：`vectorscene.solve` → `agentobjects.validate_new_objects` → `vectorcheck.check` → `describe`（复述）。
  复述**只从求解结果生成**（落到了哪个元素、它的名字与角色、哪个数据坐标），不回放 Agent 的输入。
* **写**：服务端按**同一份描述**、同一个场景指纹与 `base_revision` 重新求解、重新核对，**不收 Agent 传回的对象或坐标**；
  还要带方案里的 `echo_digest`——对不上说明 Agent 要写的不是它看过的那份复述，拒绝。只追加对象（不改已有对象），
  每个新对象带 `anchor`（锚到了哪张子图的什么上，第 4 期「可能没对准」据它重算）。锁与冲突判据与桌面保存同一份
  （`engine/doclock.py`）。核对有 `fail` 不写；`unknown` 照写但如实列出。
* **撤销**：写之前把原文件字节存进数据目录（`<状态目录>/agent-undo/`，不进项目文件夹），回执带 `undo_token`。
  撤销只在**文件还是我写下的那一份**时恢复；之后被别人改过（桌面保存、另一个 Agent）就拒绝，不替用户覆盖。

时间线（ADR 0101）按桌面每次打开的文档 id 记，插件找不到「这份排版此刻在哪条时间线上」，所以一步撤销走这里的
留存（ADR 0208 第 2 期修订）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import (
    agentobjects,
    atomicio,
    config,
    doclock,
    documents,
    layoutdir,
    layoutsession,
    mechgroup,
    projectroot,
    vectorcheck,
    vectorgeom,
    vectorscene,
)

#: 撤销留存：每份排版最多留几次（老的先删）。
UNDO_KEEP = 20

#: 错误码闭集（工具层照抄给 Agent；文案在工具层）。
ERROR_CODES = (
    "layout_not_found",
    "layout_outside_project",
    "layout_unreadable",
    "layout_format_unsupported",
    "canvas_not_found",
    "layout_changed",
    "echo_mismatch",
    "checks_failed",
    "undo_unknown",
    "undo_stale",
    "undo_unavailable",
    "bad_select",
    "bad_region",
)


#: 标注条目的写法说明（给内置助手看；插件 `server._LAYOUT_ITEMS` 是另一份字面量，`test_agent_layout_tools` 钉两份一致）
ITEMS_DOC = (
    "要加的元素（场景描述，不是坐标）。每项 {kind, name, …}：kind ∈ arrow / text / shape / curve / bracket / connector / box；"
    "位置一律写锚点 {anchor: {data|element|panel|item: …}, offset_mm?}——"
    "data = {panel, axes, x, y}（数据坐标，引擎从这次导出实测）、element = {panel, gid, point}（场景里的元素）、"
    "panel = {id, point}（子图框的方位点 nw/n/ne/w/center/e/sw/s/se）、item = {name, point}（本批里另一个元素）。"
    "box 例：{kind: box, name: frame, fit: [{panel: {id: P1}}], padding_mm: 1.5}（fit 是目标列表，每个目标是单键对象）。"
    'shape 例：{kind: shape, name: star1, shape: star, at: {anchor: {panel: {id: P1, point: nw}}, offset_mm: [8, 8]}, size_mm: [6, 6], fill: "#FFDE00", stroke: false, rotationDeg: 20}'
    "（shape 取 rect / ellipse / triangle / diamond / polygon / star；polygon、star 的 sides 3–12，star 的 starRatio 0.05–0.95，rotationDeg −360–360）。"
    + vectorscene.CURVE_DOC
    + "显著性星号 / n.s. / p 值 / n 必须写 provenance: user（用户说的）或 data（数据里算出来的），否则整批要用户确认。"
)


class LayoutError(Exception):
    def __init__(self, code: str, **detail: object) -> None:
        assert code in ERROR_CODES, code
        super().__init__(code)
        self.code = code
        self.detail = detail

    def as_dict(self) -> dict:
        return {"code": self.code, **({"detail": self.detail} if self.detail else {})}


class PanelUnavailable(Exception):
    """`measure` 量不了这张子图（码是调用方的，原样写进场景的 `unmeasured`）。"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _snapshot_receipt_is_current(panel: dict) -> bool:
    """子图上的 `figureSnapshot` 是不是「这张活图此刻输入的收据」：引用形状合法、属于这张图、修改指纹与子图 `overrides` 一致。

    桌面每次跑完脚本都给子图挂一份输出归档的引用（前端 `mergeSavedFigureSnapshots`）；输入变了前端就把它摘掉
    （`clearChangedDocumentSources`）。形状不对 / 不属于这张图 / 指纹对不上 = 它不是这张图现在的样子，当冻结，不量不绑。"""
    from . import patchspec, svgstore

    try:
        ref = svgstore.validate_reference(panel.get("figureSnapshot"))
    except ValueError:
        return False
    return ref["sourceId"] == panel.get("fileId") and ref["patchHash"] == patchspec.patch_hash(
        panel.get("overrides") or []
    )


def panel_script(panel: dict, registry) -> tuple[dict | None, str | None]:
    """子图对应的登记脚本：`(信息, None)`；量不了 / 不能绑回 `(None, 原因码)`。

    **全产品只有这一份判据**：插件的量与排版绑定（`bridge._panel_script`）、桌面量子图（`app._vector_measure_precheck`）都调它。
    信息至少有 `stem` / `script` / `entry`；运行时素材另带 `run_config`（没有 = 空串）。

    * 冻结 = **`figureOrigin`**（显式的历史输入，没有「现在的输出」）与**对不上的 `figureSnapshot`**。`figureSnapshot` 本身只是
      输出归档的收据，每张跑过的脚本图都带；它与子图此刻的输入对得上（`_snapshot_receipt_is_current`）就不是冻结。
    * 运行时素材（`fileKind: "runtime"` / `source` / `runtime:` 前缀）是**桌面用脚本现跑捕获的图**（ADR 0013），不是没有出处的位图：
      `runtimeasset.resolve` 在注册表里找得到它的脚本就是活图；三个标记不一致 = `runtime_panel`，找不到脚本 = `no_script`。
      R 脚本的活图只经桌面持有的捕获会话（ADR 0217），这里不认（`runtime_panel`）。
    * 磁盘素材走注册表的 `for_artifact`（登记的产物表 + 文件名 stem 兜底，#1251），认不得 = `no_script`。
      **`runtime:` id 绝不进 `for_artifact`**：它的 stem 兜底会把 `runtime:a/fig.py#x` 读成别的图。

    量的缓存键之前必须先过它：冻结图与活图的 `fileId` 相同，先查缓存会让冻结图冒充活图。"""
    from . import runtimeasset

    if panel.get("figureOrigin") is not None:
        return None, "composed_from_snapshot"
    if panel.get("figureSnapshot") is not None and not _snapshot_receipt_is_current(panel):
        return None, "composed_from_snapshot"
    fid = str(panel.get("fileId") or panel.get("id") or "")
    marks = (
        panel.get("fileKind") == "runtime",
        panel.get("source") is not None,
        runtimeasset.is_runtime_id(fid),
    )
    if any(marks):
        if not all(marks):
            return None, "runtime_panel"
        info = runtimeasset.resolve(fid, registry) if registry is not None else None
        if info is None:
            return None, "no_script"
        if Path(str(info["script"])).suffix.lower() == ".r":
            return None, "runtime_panel"
        return {"run_config": "", **info}, None
    info = registry.for_artifact(fid) if registry is not None and fid else None
    if info is None:
        return None, "no_script"
    return info, None


Measure = Callable[[dict, list], dict]


# ------------------------------------------------------------------ 读


@dataclass
class Layout:
    project: Path
    name: str
    path: Path
    revision: str
    doc: dict


def layout_target(project: str | Path, name: str) -> Path:
    """项目里一份排版的落盘路径；只能落在这个项目的 `tavottofile/` 下（与 `app._project_layout_target` 同一判据）。"""
    root = Path(project)
    if not isinstance(name, str) or not name or name != re.sub(r"[^\w\-一-鿿]+", "_", name):
        raise LayoutError("layout_not_found")
    if not documents.is_user_document_stem(name):
        raise LayoutError("layout_not_found")
    base = config.project_store_dir(root)
    path = base / f"{name}.json"
    if not base.resolve().is_relative_to(root.resolve()) or path.is_symlink():
        raise LayoutError("layout_outside_project")
    # 目录形态（ADR 0211 第二期）：返回的仍是逻辑路径 `<名>.json`（锁与撤销留存的身份）；当前正文由 `layoutdir` 定位
    if layoutdir.locate(base, name).problem == layoutdir.PROBLEM_SYMLINK:
        raise LayoutError("layout_outside_project")
    return path


def _current_file(path: Path) -> Path | None:
    """逻辑路径 `<名>.json` 背后当前正文的实际文件（目录形态是 `layout.json`；占位不是正文）。没有回 None。"""
    return layoutdir.locate(path.parent, path.stem).read_path


def list_layouts(project: str | Path) -> list[str]:
    base = config.project_store_dir(Path(project))
    if not base.is_dir() or base.is_symlink():
        return []
    return [
        loc.stem
        for loc in layoutdir.list_layouts(base)
        if documents.is_user_document_stem(loc.stem)
        and not (loc.read_path == loc.logical and loc.logical.is_symlink())
    ]


def open_layout(project: str | Path, name: str) -> Layout:
    path = layout_target(project, name)
    source = _current_file(path)
    if source is None:
        raise LayoutError("layout_not_found")
    try:
        data = source.read_bytes()
    except FileNotFoundError as exc:
        raise LayoutError("layout_not_found") from exc
    except OSError as exc:
        raise LayoutError("layout_unreadable") from exc
    try:
        doc = documents.loads_document(data)
    except (ValueError, documents.DocumentError) as exc:
        raise LayoutError("layout_unreadable") from exc
    # schema 3（项目）与 4（项目 + 计算图表子图，#1882 单一存储）的画布结构相同；计算图表子图没有脚本，量时只给外框
    if (
        not isinstance(doc, dict)
        or doc.get("schema") not in (documents.SCHEMA_PROJECT, documents.SCHEMA_CHART_PROJECT)
        or not isinstance(doc.get("canvases"), list)
        # 必需功能（`requires`）本构建满足不了：与 schema 过新同一档——Agent / MCP 不读不写这份（ADR 0238）
        or documents.requires_unsupported(doc)
    ):
        raise LayoutError("layout_format_unsupported")
    return Layout(Path(project), name, path, atomicio.revision_of(data), doc)


def _canvas(doc: dict, canvas_id: str | None) -> dict:
    want = canvas_id if canvas_id is not None else doc.get("activeCanvasId")
    for c in doc["canvases"]:
        if isinstance(c, dict) and c.get("id") == want:
            return c
    if canvas_id is None and doc["canvases"] and isinstance(doc["canvases"][0], dict):
        return doc["canvases"][0]
    raise LayoutError("canvas_not_found")


def effective_canvas_id(project: str | Path, name: str, canvas_id: str | None) -> str | None:
    """实际生效的画布 id（与 `_canvas` 选画布同一个函数）：不传 = 活动画布。排版读不到 / 画布不存在时回传入值（让后面的步骤照常报错）。
    绘图会话账本按它记键，免得「不传 id」与「显式传同一块的 id」各记一份、切换活动画布又误拦另一块。"""
    try:
        return _canvas(open_layout(project, name).doc, canvas_id).get("id")
    except (LayoutError, OSError):
        return canvas_id


def _figure_panels(canvas: dict) -> list[dict]:
    return [
        o
        for o in canvas.get("objects") or []
        if isinstance(o, dict) and o.get("type") == "panel" and not o.get("hidden")
    ]


def _page(canvas: dict) -> dict:
    pg = canvas.get("page") or {}
    return {"w": float(pg.get("w", 0)), "h": float(pg.get("h", 0))}


# ------------------------------------------------------------------ 量


def measure_panels(canvas: dict, items: list | None, measure: Measure) -> tuple[dict, dict, dict]:
    """→ (`panels` 给 vectorscene / vectorcheck，`refs` 短号 → 子图对象 id，`unmeasured` 短号 → 原因码)。

    短号按子图在画布上的顺序编（P1、P2…），同一份排版两次读出来一样。`items` 给了就只量它们要的数据点。"""
    wanted = vectorscene.required_data_points(items or []) if items else {}
    panels: dict = {}
    refs: dict = {}
    unmeasured: dict = {}
    for i, obj in enumerate(_figure_panels(canvas), start=1):
        pid = f"P{i}"
        refs[pid] = obj.get("id")
        reqs = wanted.get(pid, [])
        entry: dict = {"panel": obj, "requests": reqs, "data_points": []}
        try:
            got = measure(obj, reqs)
            entry["draw_manifest"] = got.get("draw_manifest")
            entry["data_points"] = got.get("data_points") or []
        except PanelUnavailable as exc:
            unmeasured[pid] = exc.code
        panels[pid] = entry
    return panels, refs, unmeasured


def read_scene(
    project: str | Path,
    name: str,
    measure: Measure,
    *,
    canvas_id: str | None = None,
    extend: Callable[[dict, dict], dict] | None = None,
) -> dict:
    """给 Agent 看的场景 + 这份排版的 `base_revision`。`extend(画布, 短号 → 子图对象 id)` 给了就把它回的键并进结果——
    同一份读到的画布（ADR 0212 的对象列表经 `vectoredit.read_scene` 走这里；本模块不 import vectoredit，免得成环）。"""
    lay = open_layout(project, name)
    canvas = _canvas(lay.doc, canvas_id)
    panels, refs, unmeasured = measure_panels(canvas, None, measure)
    page = _page(canvas)
    existing = [
        o for o in canvas.get("objects") or [] if isinstance(o, dict) and o.get("type") != "panel"
    ]
    scene = vectorscene.build_scene(panels, page=page, objects=existing)
    return {
        **(extend(canvas, refs) if extend is not None else {}),
        "layout": name,
        "canvas_id": canvas.get("id"),
        "base_revision": lay.revision,
        "page": page,
        "panels_by_ref": refs,
        "unmeasured": unmeasured,
        "scene": scene,
    }


# ------------------------------------------------------------------ 复述


def _element(panels: dict, pid: str, gid: str) -> dict | None:
    for e in ((panels.get(pid) or {}).get("draw_manifest") or {}).get("elements", []):
        if e.get("gid") == gid:
            return e
    return None


def _say_anchor(anchor: dict, panels: dict) -> dict:
    """一条锚点 → 它在求解里**实际落到**的东西（结构化 + 一句话）。"""
    kind, spec = next(iter(anchor.items()))
    if kind == "data":
        pid = spec.get("panel")
        p = panels.get(pid) or {}
        q = {"axes": spec.get("axes"), "x": spec.get("x"), "y": spec.get("y")}
        reqs = p.get("requests") or []
        res = (p.get("data_points") or [None] * len(reqs))[reqs.index(q)] if q in reqs else None
        ax = _element(panels, pid, spec.get("axes")) if isinstance(spec.get("axes"), str) else None
        return {
            "kind": "data",
            "panel": pid,
            "axes": spec.get("axes"),
            "axes_label": (ax or {}).get("label"),
            "x": spec.get("x"),
            "y": spec.get("y"),
            "measured": isinstance(res, dict) and res.get("status") == "ok",
            "text": f"{pid} 坐标轴 {spec.get('axes')} 上的数据点 (x={spec.get('x')}, y={spec.get('y')})",
        }
    if kind == "element":
        pid, gid = spec.get("panel"), spec.get("gid")
        el = _element(panels, pid, gid) or {}
        label, role = el.get("label"), el.get("role")
        # 「有名字」只认脚本显式起的 `label=`（manifest 的 `identity`，ADR 0083）；`label` 是界面上的显示名
        # （「误差棒 1」「曲线 “Sample B”」），没起名字的元素也有，不能当作用户能拿来比对的名字
        named = isinstance(el.get("identity"), str)
        shown = label if isinstance(label, str) and label else (role or "元素")
        who = f"{shown}" if named else f"{shown}（没有名字，{gid}）"
        return {
            "kind": "element",
            "panel": pid,
            "gid": gid,
            "role": role,
            "label": label,
            "named": named,
            "point": spec.get("point", "center"),
            "text": f"{pid} 里 {who} 的 {spec.get('point', 'center')}",
        }
    if kind == "panel":
        return {
            "kind": "panel",
            "panel": spec.get("id"),
            "point": spec.get("point", "center"),
            "text": f"子图 {spec.get('id')} 的 {spec.get('point', 'center')}",
        }
    return {
        "kind": "item",
        "item": spec.get("name"),
        "point": spec.get("point", "center"),
        "text": f"本批元素「{spec.get('name')}」的 {spec.get('point', 'center')}",
    }


_KIND_WORD = {
    "arrow": "箭头",
    "text": "文字",
    "shape": "形状",
    "curve": "曲线",
    "bracket": "显著性括号",
    "connector": "连线",
    "box": "外框",
}
_ROLE_WORD = {
    "from": "从",
    "to": "指向",
    "at": "放在",
    "left": "左端",
    "right": "右端",
    "member": "框住",
}


def describe(items: list, solved: dict, panels: dict) -> list[dict]:
    """每个元素一条复述：它是什么（种类、文字内容）、每个锚点实际落到了什么上、意图能不能被复述确认。

    `intent`：所有元素锚点都落在**有名字**（脚本 `label=`）的元素上、数据点都量到了 → `describable`；
    否则 `unnamed`（复述只说得出 gid / 坐标，Agent 没法拿用户的原话去比）。"""
    by_item: dict[str, list] = {}
    for rec in solved.get("anchors") or []:
        by_item.setdefault(rec["item"], []).append(rec)
    out = []
    for it in items:
        name = it.get("name")
        parts = []
        # 批量重复：整批只说一条，锚点按第一个成员说
        members = ((solved.get("repeats") or {}).get(name) or {}).get("members")
        for rec in by_item.get(members[0] if members else name, []):
            said = _say_anchor(rec["anchor"], panels)
            said["role"] = rec.get("role")
            parts.append(said)
        sure = all(
            (p["kind"] != "element" or p["named"]) and (p["kind"] != "data" or p["measured"])
            for p in parts
        )
        head = _KIND_WORD.get(it.get("kind"), it.get("kind"))
        if it.get("kind") == "text":
            head += f"「{it.get('text')}」"
        if members:
            head += f"「{name}」× {len(members)}"
        body = "；".join(f"{_ROLE_WORD.get(p['role'], p['role'] or '')} {p['text']}" for p in parts)
        out.append(
            {
                "item": name,
                "kind": it.get("kind"),
                "anchors": parts,
                "intent": "describable" if sure else "unnamed",
                "text": f"{head}：{body}" if body else head,
            }
        )
    return out


def echo_digest(echo: list[dict], items: list) -> str:
    """复述 + 原描述的摘要：写入时必须带回它。描述改了（哪怕只改了偏移，复述不变）摘要就变，
    Agent 要写的就不是它看过、拿去和用户原话比过的那一份。"""
    raw = json.dumps(
        {"echo": echo, "items": items}, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------ 方案


def _anchor_specs(it: object) -> list[dict]:
    """一个元素描述里出现的全部锚点（端点、落点、括号两端、外框成员不算——成员是本批名字）。"""
    out = []
    if not isinstance(it, dict):
        return out
    for v in it.values():
        if isinstance(v, dict) and isinstance(v.get("anchor"), dict) and len(v["anchor"]) == 1:
            out.append(v["anchor"])
    return out


def _taken_ids(doc: dict) -> set[str]:
    taken: set[str] = set()
    for c in doc.get("canvases") or []:
        for o in (c or {}).get("objects") or []:
            if isinstance(o, dict):
                if isinstance(o.get("id"), str):
                    taken.add(o["id"])
                for g in [o.get("groupId"), *(o.get("groupPath") or [])]:
                    if isinstance(g, str):
                        taken.add(g)
    return taken


def _persisted_anchor(name: str, solved: dict, refs: dict) -> dict | None:
    """写进对象的 `anchor`：这个元素的每个锚点（子图换成子图对象 id，第 4 期按它重算）。"""
    roles = []
    for rec in solved.get("anchors") or []:
        if rec.get("item") != name:
            continue
        kind, spec = next(iter(rec["anchor"].items()))
        spec = dict(spec)
        if kind in ("data", "element"):
            spec["panel"] = refs.get(spec.get("panel"))
        elif kind == "panel":
            spec["id"] = refs.get(spec.get("id"))
        entry = {"role": rec.get("role"), kind: spec}
        if rec.get("offset_mm") not in (None, [0.0, 0.0], [0, 0]):
            entry["offset_mm"] = rec["offset_mm"]
        # 单落点的要记贴锚点的是哪个方位点：引线跟随缩放子图时按它反推原来指着哪
        if rec.get("role") == "at" and isinstance(rec.get("attach"), str):
            entry["attach"] = rec["attach"]
        if isinstance(rec.get("identity"), str):
            entry["identity"] = rec["identity"]
        roles.append(entry)
    return {"v": 1, "by": "agent", "anchors": roles} if roles else None


def _plan(lay: Layout, canvas: dict, items: list, measure: Measure, fingerprint, profile) -> dict:
    panels, refs, unmeasured = measure_panels(canvas, items, measure)
    page = _page(canvas)
    # 量不了的子图上要数据 / 元素锚点：说清楚是这张图没量到，不让它在求解里变成「找不到这个元素」
    for it in items if isinstance(items, list) else []:
        for spec in _anchor_specs(it):
            kind, body = next(iter(spec.items()))
            pid = body.get("panel") if isinstance(body, dict) else None
            if kind in ("data", "element") and pid in unmeasured:
                err = {
                    "code": "anchor_unresolvable",
                    "item": it.get("name"),
                    "detail": {"panel": pid, "reason": unmeasured[pid]},
                }
                return {"ok": False, "errors": [err], "unmeasured": unmeasured}
    # 指纹只含子图落位与这次导出绘制的 manifest（不含数据点请求）：读场景时拿到的那个在这里照样核得上
    if fingerprint is not None:
        if fingerprint != vectorscene.scene_fingerprint(panels, page):
            return {"ok": False, "errors": [{"code": "scene_stale"}], "unmeasured": unmeasured}
    # `item` 锚点：本批里没有这个名字时，找画布上已落地的对象（显示名 / 组名，与矢量编辑的 `add` 同一套解析，ADR 0223 第 2 期先决 ①）
    live = [o for o in canvas.get("objects") or [] if isinstance(o, dict)]
    solved = vectorscene.solve(
        items,
        panels,
        page=page,
        canvas_items=vectorgeom.canvas_name_table(live),
        canvas_objects=live,
    )
    if not solved["ok"]:
        return {"ok": False, "errors": solved["errors"], "unmeasured": unmeasured}
    vectorgeom.stamp_canvas_refs(solved, items, live)
    checked = agentobjects.validate_new_objects(solved["objects"], taken_ids=_taken_ids(lay.doc))
    if not checked["ok"]:
        return {"ok": False, "errors": checked["errors"], "unmeasured": unmeasured}
    existing = [
        o
        for o in canvas.get("objects") or []
        if isinstance(o, dict) and o.get("type") == "text" and not o.get("hidden")
    ]
    verdict = vectorcheck.check(
        solved,
        checked["objects"],
        panels,
        items,
        page=page,
        profile=profile,
        existing_texts=existing,
    )
    echo = describe(items, solved, panels)
    objects = []
    group_of = vectorscene.repeat_groups(solved, checked)
    sole = vectorscene.sole_repeats(solved)
    by_real = {real: local for local, real in checked["id_map"].items()}
    for obj in checked["objects"]:
        a = _persisted_anchor(by_real.get(obj["id"], ""), solved, refs)
        for e in (a or {}).get("anchors") or []:
            spec = e.get(
                "item"
            )  # 同批目标：补记它落成的对象 id（引线跟随靠它，与矢量编辑的 `add` 同一个字段）
            if isinstance(spec, dict) and "id" not in spec and "group" not in spec:
                if spec.get("name") in group_of:  # 锚在批量重复的整批上：目标是那个组
                    spec["group"] = group_of[spec["name"]]
                elif tid := checked["id_map"].get(sole.get(spec.get("name"), spec.get("name"))):
                    spec["local_id"] = tid
        objects.append({**obj, **({"anchor": a} if a else {})})
    failed = [f for f in verdict["facts"] if f["status"] == "fail"]
    return {
        "ok": not failed,
        "objects": objects,
        "facts": verdict["facts"],
        "failed": failed,
        "unverified": [f for f in verdict["facts"] if f["status"] == "unknown"],
        "statistical": solved.get("statistical") or [],
        "echo": echo,
        "echo_digest": echo_digest(echo, items),
        "unmeasured": unmeasured,
        "errors": [{"code": "checks_failed"}] if failed else [],
    }


def propose(
    project: str | Path,
    name: str,
    items: list,
    measure: Measure,
    *,
    base_revision: str,
    fingerprint: str | None = None,
    canvas_id: str | None = None,
    profile: dict | None = None,
) -> dict:
    """方案：不写盘。`ok` 为真 = 核对没有 `fail`（可以写）；回复述、核对事实、待写对象。"""
    lay = open_layout(project, name)
    if doclock.revision_conflict(base_revision, lay.revision):
        raise LayoutError("layout_changed", revision=lay.revision)
    canvas = _canvas(lay.doc, canvas_id)
    return {
        "base_revision": lay.revision,
        **_plan(lay, canvas, items, measure, fingerprint, profile),
    }


# ------------------------------------------------------------------ 写 / 撤销


def _undo_dir(project: Path, name: str) -> Path:
    """撤销留存的目录：按项目的**真实路径**取键——插件拿到的项目路径与桌面后端的不一定是同一种写法（macOS 上
    `/var/...` 与 `/private/var/...`、符号链接别名），按原样算会把同一个项目的留存放进两个目录，桌面认不出插件写的。"""
    key = hashlib.sha256(
        layoutsession.project_key(Path(project).resolve()).encode("utf-8")
    ).hexdigest()[:16]
    return layoutsession.canonical_state_dir() / "agent-undo" / key / name


def commit(
    project: str | Path,
    name: str,
    items: list,
    measure: Measure,
    *,
    base_revision: str,
    echo_digest_seen: str,
    fingerprint: str | None = None,
    canvas_id: str | None = None,
    profile: dict | None = None,
    before_write: Callable[[], None] | None = None,
) -> dict:
    """服务端重新求解、重新核对，复述摘要对得上才写；只追加对象。回 `{revision, added, undo_token, plan}`。"""
    lay = open_layout(project, name)
    if doclock.revision_conflict(base_revision, lay.revision):
        raise LayoutError("layout_changed", revision=lay.revision)
    canvas = _canvas(lay.doc, canvas_id)
    plan = _plan(lay, canvas, items, measure, fingerprint, profile)
    if not plan["ok"]:
        return {"written": False, "plan": plan}
    if plan["echo_digest"] != echo_digest_seen:
        raise LayoutError("echo_mismatch")

    def append(target: dict) -> None:
        target.setdefault("objects", []).extend(plan["objects"])

    after, token = write_canvas(project, name, lay, canvas.get("id"), append, before_write)
    return {
        "written": True,
        "revision": after,
        "added": [o["id"] for o in plan["objects"]],
        "undo_token": token,
        "plan": plan,
    }


def write_canvas(
    project: str | Path,
    name: str,
    lay: Layout,
    canvas_id,
    mutate,
    before_write: Callable[[], None] | None = None,
    *,
    undo_extra: dict | None = None,
) -> tuple[str, str]:
    """在文档锁里改一张画布并落盘：再核修订号 → 读正文 → `mutate(画布)` → 校验 → **先**存撤销副本 → 原子替换排版。
    回 `(新修订号, undo_token)`。追加（`commit`）与补丁（`vectoredit.commit`）共用这一段，锁 / 撤销 / 冲突判据只有一份。

    `before_write` 在锁里、落任何盘之前调一次，抛异常就什么都不写：`commit` 要重量子图（可能很久），期间用户停了任务的
    调用方在这里再查一次。"""

    def build(doc: dict) -> None:
        mutate(_canvas(doc, canvas_id))  # 只原地改；mutate 的返回值（如列表推导）一律不当作替换文档

    return write_document(project, name, lay, build, before_write, undo_extra=undo_extra)


def write_document(
    project: str | Path,
    name: str,
    lay: Layout,
    build: Callable[[dict], dict | None],
    before_write: Callable[[], None] | None = None,
    *,
    undo_extra: dict | None = None,
) -> tuple[str, str]:
    """`write_canvas` 的整份文档版本（版本时间线「恢复」要换整份项目 / 盖一张画布，ADR 0248 第 4 期）：

    文档锁 → 再核修订号 → 读正文 → `build(doc)`（原地改，或回一份新文档替换）→ 校验 → **先**存撤销副本 → 原子替换排版。
    回 `(新修订号, undo_token)`；撤销与标注 / 矢量编辑共用 `undo`。锁 / 撤销 / 冲突判据只有这一份。"""
    with doclock.document_lock(lay.path):
        source = _current_file(lay.path)
        try:
            if source is None:
                raise LayoutError("layout_not_found")
            before = source.read_bytes()
        except OSError as exc:
            raise LayoutError("layout_unreadable") from exc
        if atomicio.revision_of(before) != lay.revision:
            raise LayoutError("layout_changed", revision=atomicio.revision_of(before))
        doc = documents.loads_document(before)
        replaced = build(doc)
        if replaced is not None:
            doc = replaced
        documents.validate_document(doc)
        data = atomicio.dumps_json(doc, indent=1)
        after = atomicio.revision_of(data)
        if before_write is not None:
            before_write()
        # 撤销副本**先**落盘，再换排版文件：副本存不下（数据目录只读、磁盘满）就不写——不交出一次没有撤销的写入
        try:
            token = _save_undo(Path(project), name, before, lay.revision, after, undo_extra)
        except OSError as exc:
            raise LayoutError("undo_unavailable") from exc
        _write_current(lay.path, data)
    return after, token


def _write_current(path: Path, data: bytes) -> None:
    """写当前正文：经 `layoutdir`（目录形态进 `layout.json`，绝不把正文盖在占位上）。调用方持逻辑路径的文档锁。"""
    try:
        layoutdir.write(path.parent, path.stem, data)
    except layoutdir.LayoutDirError as exc:
        raise LayoutError(
            "layout_outside_project"
            if exc.code == layoutdir.PROBLEM_SYMLINK
            else "layout_unreadable"
        ) from exc


def _save_undo(
    project: Path,
    name: str,
    before: bytes,
    before_rev: str,
    after_rev: str | None,
    extra: dict | None = None,
) -> str:
    d = _undo_dir(project, name)
    projectroot.mkdirs(d)
    token = f"u{int(time.time() * 1000):x}{os.urandom(3).hex()}"
    atomicio.write_bytes(d / f"{token}.json", before)
    atomicio.write_json(
        d / f"{token}.meta", {**(extra or {}), "before": before_rev, "after": after_rev}
    )
    # 清理老副本只是省地方：失败了不影响这一次写入
    try:
        metas = sorted(d.glob("*.meta"), key=lambda p: p.stat().st_mtime)
        for old in metas[:-UNDO_KEEP]:
            for p in (old, old.with_suffix(".json")):
                p.unlink(missing_ok=True)
    except OSError:
        pass
    return token


def undo(project: str | Path, name: str, token: str) -> dict:
    """把排版恢复到那次写入之前——只在磁盘上还是那次写下的那一份时。"""
    if not isinstance(token, str) or not re.fullmatch(r"u[0-9a-f]+", token):
        raise LayoutError("undo_unknown")
    path = layout_target(project, name)
    d = _undo_dir(Path(project), name)
    meta_p, body_p = d / f"{token}.meta", d / f"{token}.json"
    try:
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        before = body_p.read_bytes()
    except (OSError, ValueError) as exc:
        raise LayoutError("undo_unknown") from exc
    with doclock.document_lock(path):
        source = _current_file(path)
        current = atomicio.existing_revision(source) if source is not None else None
        if current != meta.get("after"):
            raise LayoutError("undo_stale", revision=current)
        _write_current(path, before)
        restored = atomicio.revision_of(before)
    for p in (meta_p, body_p):
        p.unlink(missing_ok=True)
    out = {"revision": restored, "restored_to": meta.get("before")}
    if meta.get("created_style"):
        # 那次写入还新建了一套样式（按期刊调整）：同一次撤销里删掉它（改过 / 别处在用则保留）
        from . import stylerelease

        out["style"] = stylerelease.release_style(project, meta["created_style"])
    return out


# ------------------------------------------------------------------ 局部图


def _panel_payload(o: dict) -> dict:
    """子图对象 → 合成用的载荷（与前端 `exportPayload` 的 panel 分支同一组几何字段：框、裁剪、旋转、翻转、不透明度）。"""
    out = {
        "type": "panel",
        # 按子图对象 id：同一张图的两个实例各自解析到自己量出来的那份 PDF
        "id": o.get("id") or o.get("fileId"),
        "x_mm": float(o["x"]),
        "y_mm": float(o["y"]),
        "w_mm": float(o["w"]),
        "h_mm": float(o["h"]),
    }
    if isinstance(o.get("crop"), dict):
        out["crop"] = o["crop"]
    if o.get("rotation"):
        out["rotation"] = o["rotation"]
    if o.get("opacity") is not None:
        out["opacity"] = o["opacity"]
    if o.get("flipH"):
        out["flip_h"] = True
    if o.get("flipV"):
        out["flip_v"] = True
    return out


def preview(
    canvas: dict,
    objects: list[dict],
    panel_pdfs: dict[str, str],
    *,
    margin_mm: float = 4.0,
    width_px: int = 1000,
    focus: list[dict] | None = None,
) -> dict | None:
    """这批新对象合成到画布上之后，框住它们的那一块（PNG 字节 + 区域毫米）。

    **真合成**（`rendercore.plan.compile_page` + `pdfwriter`，与成品同一条路）：子图源用这次量它们时导出的那份 PDF
    （`panel_pdfs`：子图对象 id → 路径），没量到的子图不画（局部图里留白，`missing` 列出来）。给 Agent 看图自查用，
    不是交付物；画不出来回 None（不让方案因此失败）。"""
    import tempfile

    from PIL import Image

    from ..rendercore import facade, pdfwriter, plan as rc_plan, sources as rc_sources

    # `focus`：框住哪些对象（缺省 = 新对象）。改已有对象时（ADR 0212）画布本身已是改后的样子、`objects` 为空，
    # 框住的是改前与改后的位置
    box = focus if focus is not None else objects
    if not box:
        return None
    page = _page(canvas)
    xs0 = [o["x"] for o in box]
    ys0 = [o["y"] for o in box]
    xs1 = [o["x"] + o["w"] for o in box]
    ys1 = [o["y"] + o["h"] for o in box]
    region = [
        max(0.0, min(xs0) - margin_mm),
        max(0.0, min(ys0) - margin_mm),
        min(page["w"], max(xs1) + margin_mm),
        min(page["h"], max(ys1) + margin_mm),
    ]
    if region[2] - region[0] <= 0 or region[3] - region[1] <= 0:
        return None

    class _Measured:
        def resolve(self, obj: dict):
            path = panel_pdfs.get(str(obj.get("id", "")))
            if path is None:
                raise rc_sources.SourceError(
                    "source_missing", "not measured", {"figure": str(obj.get("id"))}
                )
            return rc_sources.FrozenSource(
                artifact=rc_sources.static_artifact(Path(path), str(obj.get("id"))), path=Path(path)
            )

    # 按画布上原来的层级顺序：子图（量到的）与画布上已有的可见矢量对象都画进去，新对象叠在最上面——
    # 局部图就是写入后那一块的样子（漏掉已有的标注，Agent 比对的就是另一张图，Codex #2213）
    layers, missing = [], []
    # 剪切组（ADR 0191）：组里有蒙版（`clipMask`）的，成员导出时只露出蒙版里的部分——这里没有那套裁剪链
    # （前端 `exportPayload.toExportObjects` 的 `groupMasks` / `clipChainOf`），整个画出来会把裁掉的内容叠到新标注上，
    # 所以蒙版与组里的成员都不画，如实列进 `missing_panels`（Codex #2213）
    objs = [o for o in canvas.get("objects") or [] if isinstance(o, dict)]

    def chain(o: dict) -> list[str]:
        gp = o.get("groupPath")
        return [
            g for g in (gp if isinstance(gp, list) else [o.get("groupId")]) if isinstance(g, str)
        ]

    clipped_groups = {g for o in objs if o.get("clipMask") for g in chain(o)[-1:]}
    for o in objs:
        if o.get("clipMask") or set(chain(o)) & clipped_groups:
            missing.append(o.get("id"))
            continue
        if o.get("hidden"):
            continue
        if o.get("type") == "panel":
            if str(o.get("id")) in panel_pdfs:
                layers.append(_panel_payload(o))
            else:
                missing.append(o.get("id"))
        elif o.get("type") in ("text", "arrow", "shape", "path"):
            try:
                layers += agentobjects.to_export_objects([o])
            except (KeyError, TypeError, ValueError):
                missing.append(o.get("id"))  # 缺必填键的对象（外部工具写的）：画不出来，如实列出
    try:
        provider = facade.provider()
        compiled = rc_plan.compile_page(
            page["w"],
            page["h"],
            layers + agentobjects.to_export_objects(objects),
            sources=_Measured(),
            faces=provider,
        )
        with tempfile.TemporaryDirectory(prefix="tavotto-annotate-") as tmp:
            pdf = Path(tmp) / "page.pdf"
            pdfwriter.write_pdf(
                compiled.page,
                pdf,
                provider,
                {k: rc_sources.read_frozen(fs) for k, fs in compiled.sources.items()},
            )
            px_per_mm = width_px / (region[2] - region[0])
            full_w = int(min(6000, max(200, page["w"] * px_per_mm)))
            png = Path(tmp) / "page.png"
            facade.render_preview_png(pdf, full_w, png)
            img = Image.open(png)
            img.load()
        k = img.width / page["w"]
        crop = img.crop(
            (
                int(region[0] * k),
                int(region[1] * k),
                min(img.width, int(region[2] * k + 0.999)),
                min(img.height, int(region[3] * k + 0.999)),  # 越过图边的那一行会被补成黑线
            )
        )
        import io

        buf = io.BytesIO()
        crop.save(buf, format="PNG")
    except Exception:  # noqa: BLE001 — 局部图是自查辅助，画不出来不影响方案
        return None
    return {"png": buf.getvalue(), "region_mm": region, "missing_panels": missing}


# ------------------------------------------------------------------ 渲染截图（ADR 0223 §3.2：「看」）

RENDER_MIN_PX = 200
RENDER_MAX_PX = 1600  # 长边上限（与 `tavotto_open_figure` 的预览同一量级）
RENDER_DEFAULT_PX = 1000
#: PNG 超过这个体积就自动降到 `RENDER_FALLBACK_PX` 再画一遍（回包里写明降了）
RENDER_MAX_BYTES = 1_500_000
RENDER_FALLBACK_PX = 800
RENDER_FACTS_OBJECTS = 60  # `facts.objects` 最多列多少个（体积）
RENDER_FACTS_OVERLAPS = 30
FRAME_MARGIN_MM = 1.0  # 按示意图框裁时四周留的白边，框线才完整


def _frame_words() -> tuple[str, ...]:
    return tuple(mechgroup.role_word("frame", loc) for loc in ("zh", "en"))


def _frames_of(canvas: dict) -> list[dict]:
    """画布上的示意图框外框线（按图层顺序，越靠后越新）。"""
    words = _frame_words()
    return [
        o
        for o in canvas.get("objects") or []
        if isinstance(o, dict)
        and o.get("type") == "shape"
        and not o.get("hidden")
        and str(o.get("name") or "").startswith(words)
    ]


def resolve_region(
    canvas: dict,
    region: object = "frame",
    *,
    frame: str | None = None,
    region_mm: object = None,
) -> tuple[list[float], dict]:
    """要截哪一块：回 `([x0, y0, x1, y1]（画布毫米，已夹进页面）, 说明)`。

    `region_mm = [x, y, w, h]` 优先；否则 `region` = `"page"`（整页）或 `"frame"`（缺省：`frame` 点名的示意图框——按外框线显示名或组名——
    没点名就取最新的一个；画布上没有示意图框就退回整页，说明里写 `fell_back: "page"`）。写错回 `bad_region`。"""
    page = _page(canvas)
    note: dict = {}
    if region_mm is not None:
        if (
            not isinstance(region_mm, (list, tuple))
            or len(region_mm) != 4
            or not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) < 1e6
                for v in region_mm
            )
            or region_mm[2] <= 0
            or region_mm[3] <= 0
        ):
            raise LayoutError("bad_region", field="region_mm")
        x, y, w, h = (float(v) for v in region_mm)
        box = [x, y, x + w, y + h]
        note["by"] = "region_mm"
    elif region == "page":
        box = [0.0, 0.0, page["w"], page["h"]]
        note["by"] = "page"
    elif region in ("frame", None):
        frames = _frames_of(canvas)
        pick = None
        if frame is not None:
            if not isinstance(frame, str):
                raise LayoutError("bad_region", field="frame")
            names = {
                g: n
                for o in frames
                for g, n in (o.get("groupNames") or {}).items()
                if isinstance(g, str) and isinstance(n, str)
            }
            for o in frames:
                gid_names = {names.get(g) for g in [o.get("groupId"), *(o.get("groupPath") or [])]}
                if o.get("name") == frame or frame in gid_names:
                    pick = o
            if pick is None:
                raise LayoutError("bad_region", field="frame")
        elif frames:
            pick = frames[-1]
        if pick is None:
            box = [0.0, 0.0, page["w"], page["h"]]
            note.update(by="page", fell_back="page")
        else:
            bx, by, bw, bh = vectorgeom.rotated_box(pick)
            m = FRAME_MARGIN_MM
            box = [bx - m, by - m, bx + bw + m, by + bh + m]
            note.update(by="frame", frame=pick.get("name"))
    else:
        raise LayoutError("bad_region", field="region")
    box = [
        max(0.0, box[0]),
        max(0.0, box[1]),
        min(page["w"], box[2]),
        min(page["h"], box[3]),
    ]
    if box[2] - box[0] <= 0 or box[3] - box[1] <= 0:
        raise LayoutError("bad_region", field="region_mm")
    return box, note


def render_facts(canvas: dict, region: list[float]) -> dict:
    """非视觉兜底（ADR 0223 §3.2）：这一块里每个对象的类型、名字、毫米外接框、组，以及互相交叠的对（示意图框外框线与它里面的东西不算交叠）。
    纯文字、只含对象名与几何，不含脚本 / 数据；体积有上限（`truncated` 如实标）。"""
    words = _frame_words()
    rows, boxes = [], {}
    for o in canvas.get("objects") or []:
        if (
            not isinstance(o, dict)
            or o.get("hidden")
            or not all(k in o for k in ("x", "y", "w", "h"))
        ):
            continue
        bx, by, bw, bh = vectorgeom.rotated_box(o)
        if bx >= region[2] or by >= region[3] or bx + bw <= region[0] or by + bh <= region[1]:
            continue
        name = str(o.get("name") or o.get("id"))
        boxes[o.get("id")] = (
            name,
            (bx, by, bw, bh),
            name.startswith(words) and o.get("type") == "shape",
        )
        text = o.get("text") if o.get("type") == "text" else None
        rows.append(
            {
                "id": o.get("id"),
                "type": o.get("type"),
                "name": name,
                **({"text": str(text)[:40]} if text else {}),
                "box_mm": [round(v, 2) for v in (bx, by, bw, bh)],
                **({"group": o["groupId"]} if o.get("groupId") else {}),
            }
        )
    ids = list(boxes)
    overlaps = []
    for i, a in enumerate(ids):
        na, ba, fa = boxes[a]
        for b in ids[i + 1 :]:
            nb, bb, fb = boxes[b]
            if fa or fb:
                continue
            ox = min(ba[0] + ba[2], bb[0] + bb[2]) - max(ba[0], bb[0])
            oy = min(ba[1] + ba[3], bb[1] + bb[3]) - max(ba[1], bb[1])
            if ox > 0.05 and oy > 0.05:
                overlaps.append({"a": na, "b": nb, "area_mm2": round(ox * oy, 2)})
    overlaps.sort(key=lambda r: -r["area_mm2"])
    return {
        "region_mm": [round(v, 2) for v in region],
        "objects": rows[:RENDER_FACTS_OBJECTS],
        "objects_total": len(rows),
        "overlaps": overlaps[:RENDER_FACTS_OVERLAPS],
        "overlaps_total": len(overlaps),
        "truncated": len(rows) > RENDER_FACTS_OBJECTS or len(overlaps) > RENDER_FACTS_OVERLAPS,
    }


def clamp_render_px(max_px: object = None) -> int:
    """截图的长边像素：缺省 `RENDER_DEFAULT_PX`，夹进 `[RENDER_MIN_PX, RENDER_MAX_PX]`；不是数 → `LayoutError(bad_region)`。
    插件的 `tavotto_layout_render` 与内置改图助手的看图（`drawingreview`）**共用这一处**，别各写一份。"""
    px = RENDER_DEFAULT_PX if max_px is None else max_px
    if isinstance(px, bool) or not isinstance(px, (int, float)) or px != px:
        raise LayoutError("bad_region", field="max_px")
    return int(min(RENDER_MAX_PX, max(RENDER_MIN_PX, px)))


def render_bounded(draw: Callable[[int], dict | None], px: int) -> tuple[dict | None, int, bool]:
    """按 `px`（长边）画一次；PNG 超过 `RENDER_MAX_BYTES` 且还能降就降到 `RENDER_FALLBACK_PX` 再画一次。
    `draw(长边像素) -> {"png": 字节, …} | None`（None = 没画出来）→ `(结果, 实际长边像素, 是否降过)`。"""
    pv = draw(px)
    if pv is not None and len(pv["png"]) > RENDER_MAX_BYTES and px > RENDER_FALLBACK_PX:
        smaller = draw(RENDER_FALLBACK_PX)
        if smaller is not None:
            return smaller, RENDER_FALLBACK_PX, True
    return pv, px, False


def render(
    project: str | Path,
    name: str,
    measure: Measure,
    panel_pdfs: dict[str, str],
    *,
    canvas_id: str | None = None,
    region: object = "frame",
    frame: str | None = None,
    region_mm: object = None,
    max_px: object = None,
) -> dict:
    """只读：把排版（写入后的样子，不是 plan 时的模拟）的一块渲染成 PNG 给 Agent 看。不改文档、不写盘（PNG 只在返回值里）。

    `panel_pdfs` 由 `measure` 在量子图时填（子图对象 id → 这次导出的 PDF），与方案的局部图同一条真合成路径（`preview`）。
    回 `{revision, region_mm, region, width_px（长边像素）, png（字节；None = 没画出来）, missing_panels, downscaled, facts}`。"""
    px = clamp_render_px(max_px)
    lay = open_layout(project, name)
    canvas = _canvas(lay.doc, canvas_id)
    box, note = resolve_region(canvas, region, frame=frame, region_mm=region_mm)
    measure_panels(
        canvas, None, measure
    )  # 量一遍子图，`measure` 顺手把各自的 PDF 记进 `panel_pdfs`
    focus = [{"x": box[0], "y": box[1], "w": box[2] - box[0], "h": box[3] - box[1]}]
    rw, rh = box[2] - box[0], box[3] - box[1]

    def wpx(long_edge: int) -> float:  # `preview` 的 width_px 是区域的**宽**；`max_px` 说的是长边
        return long_edge * rw / max(rw, rh)

    pv, px, downscaled = render_bounded(
        lambda long_edge: preview(
            canvas, [], panel_pdfs, margin_mm=0.0, width_px=wpx(long_edge), focus=focus
        ),
        px,
    )
    return {
        "revision": lay.revision,
        "region_mm": [round(v, 2) for v in box],
        "region": note,
        "width_px": px,
        "png": pv["png"] if pv is not None else None,
        "missing_panels": pv["missing_panels"] if pv is not None else [],
        "downscaled": downscaled,
        "facts": render_facts(canvas, box),
    }


# ------------------------------------------------------------------ 并进桌面（ADR 0208 §五「把 Agent 加的并进来」）


def agent_additions(project: str | Path, name: str, base_revision: str) -> dict | None:
    """桌面拿着基线 `base_revision`、磁盘上已是别的修订号时：这中间是不是**只有** Agent 写过？是的话，改了什么？

    是 → `{"revision": 磁盘修订号, "count": 动到的对象数, "canvases": [每张有改动的画布]}`，每张画布
    `{"id", "added": [新对象], "changed": [{"before", "after"}], "deleted": [删前的对象], "base_order": [基线 id 顺序],
    "color_owned"? / "palette_owned"?: {"before", "after"}（配色写色的登记）,
    "order": [此刻 id 顺序], "reordered": bool, "layout_groups"?: {"before", "after"}, "style_tokens"?: {"before", "after"}}`。桌面按字段三方合并（只改 Agent
    改过的字段、且桌面这边那几个字段还是基线的值才并），把基线推到 `revision`；否 → None（照旧走覆盖 / 另存）。

    判据全部来自撤销留存，不猜：

    * 从 `base_revision` 起，每一步都必须是一次 Agent 写入（加标注 0208 或编辑补丁 0212，留存里 `before` = 上一步的 `after`），
      一直走到磁盘此刻的修订号；中间有任何一步不是 Agent 写的（桌面别的窗口、外部工具）、或留存已被清掉，链就断了 → None；
    * 基线那一份的正文（第一步留存的写前字节，修订号核过）与磁盘此刻的正文相比：画布以外的键、画布的增删与顺序、画布上
      除 `objects` / `layoutGroups` / `styleTokens`（样式变量，`set_tokens`）以外的键都必须相同（Agent 的工具不改这些）——否则 None。
    """
    path = layout_target(project, name)
    source = _current_file(path)
    try:
        if source is None:
            return None
        data = source.read_bytes()
    except OSError:
        return None
    current = atomicio.revision_of(data)
    if current == base_revision:
        return None
    d = _undo_dir(Path(project), name)
    by_before: dict[str, tuple[str, str | None]] = {}
    try:
        metas = list(d.glob("*.meta"))
    except OSError:
        return None
    for m in metas:
        try:
            meta = json.loads(m.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict) and isinstance(meta.get("before"), str):
            by_before[meta["before"]] = (m.stem, meta.get("after"))
    rev, first = base_revision, None
    for _ in range(UNDO_KEEP + 1):
        step = by_before.get(rev)
        if step is None:
            return None
        first = first or step[0]
        rev = step[1]
        if rev == current:
            break
    else:
        return None
    if rev != current or first is None:
        return None
    try:
        base_bytes = (d / f"{first}.json").read_bytes()
    except OSError:
        return None
    if atomicio.revision_of(base_bytes) != base_revision:
        return None
    try:
        base, now = documents.loads_document(base_bytes), documents.loads_document(data)
    except (ValueError, documents.DocumentError):
        return None
    if not isinstance(base, dict) or not isinstance(now, dict):
        return None
    if {k: v for k, v in base.items() if k != "canvases"} != {
        k: v for k, v in now.items() if k != "canvases"
    }:
        return None
    bc, nc = base.get("canvases") or [], now.get("canvases") or []
    if len(bc) != len(nc):
        return None
    out, count = [], 0
    for b, n in zip(bc, nc):
        if not isinstance(b, dict) or not isinstance(n, dict) or b.get("id") != n.get("id"):
            return None
        fixed = ("objects", "layoutGroups", "styleTokens", "paletteOwned", "colorKeys")
        if {k: v for k, v in b.items() if k not in fixed} != {
            k: v for k, v in n.items() if k not in fixed
        }:
            return None
        # 配色写色会顺手记登记：色键表只许 `owned` 变（方案 / 组是用户选的，Agent 不改）
        bk, nk = b.get("colorKeys"), n.get("colorKeys")
        if bk != nk and not (
            isinstance(bk, dict)
            and isinstance(nk, dict)
            and {**bk, "owned": 0} == {**nk, "owned": 0}
        ):
            return None
        diff = _objects_diff(b.get("objects") or [], n.get("objects") or [])
        if diff is None:
            return None
        if b.get("layoutGroups") != n.get("layoutGroups"):
            diff["layout_groups"] = {
                "before": b.get("layoutGroups"),
                "after": n.get("layoutGroups"),
            }
        if b.get("styleTokens") != n.get(
            "styleTokens"
        ):  # `set_tokens`（ADR 0223 §五）：画布级样式变量也是 Agent 会改的
            diff["style_tokens"] = {"before": b.get("styleTokens"), "after": n.get("styleTokens")}
        if bk != nk:
            diff["color_owned"] = {"before": bk.get("owned"), "after": nk.get("owned")}
        if b.get("paletteOwned") != n.get("paletteOwned"):
            diff["palette_owned"] = {
                "before": b.get("paletteOwned"),
                "after": n.get("paletteOwned"),
            }
        touched = len(diff["added"]) + len(diff["changed"]) + len(diff["deleted"])
        extra = ("layout_groups", "style_tokens", "color_owned", "palette_owned")
        if touched or diff["reordered"] or any(k in diff for k in extra):
            out.append({"id": n.get("id"), **diff})
            count += touched
    if not out:
        return None
    return {"revision": current, "canvases": out, "count": count}


def _objects_diff(bo: list, no: list) -> dict | None:
    """基线 → 此刻的对象差：新加 / 改了 / 删了（按 id）+ 顺序。对象没有 id 或 id 重复 = 说不清，None。"""

    def by_id(objs: list) -> dict | None:
        out: dict = {}
        for o in objs:
            if not isinstance(o, dict) or not isinstance(o.get("id"), str) or o["id"] in out:
                return None
            out[o["id"]] = o
        return out

    b, n = by_id(bo), by_id(no)
    if b is None or n is None:
        return None
    base_order, order = list(b), list(n)
    common_b = [i for i in base_order if i in n]
    common_n = [i for i in order if i in b]
    return {
        "added": [n[i] for i in order if i not in b],
        "changed": [{"before": b[i], "after": n[i]} for i in common_n if b[i] != n[i]],
        "deleted": [b[i] for i in base_order if i not in n],
        "base_order": base_order,
        "order": order,
        "reordered": common_b != common_n,
    }
