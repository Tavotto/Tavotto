"""整页排版的导出与预检（ADR 0248 第 1 期：宿主插件的 `tavotto_layout_export` / `tavotto_layout_preflight`）。

桌面「导出」是前端 `lib/exportRequest` + `lib/exportPayload.toExportObjects` 造请求，交给 `app._export_produce_rendercore`
→ `rendercore.job.produce`（真正合成 PDF / PNG / TIFF / SVG）。宿主插件的 MCP 进程没有 Flask，也没有桌面的快照归档链，
所以这里只做**插件能用的那一半**，合成仍是同一个 `rendercore.job.produce`：

* **载荷**：与改图助手看图修正同一份转换（`drawingreview.export_objects` 的子图 + `agentobjects.to_export_objects`
  的文字 / 箭头 / 形状 / 路径）。**不在 Python 里移植**前端的剪切链 / 路径文字 / 原图字体 / 竖排 / 计算图表 / 快照面板
  （那会变成新的严格同源对）：画布里出现任何一项就整页拒绝（`unfaithful`），绝不静默漏画——这是交付文件，不是看图用的截图。
* **子图源**：由调用方（桥）经 worker 带排版里的 `overrides` 现画（与 `tavotto_layout_render` 同一份量）；没有脚本、没有 overrides 的磁盘图
  走 `rendercore.sources.StaticSourceResolver`；其它（冻结快照 / R 捕获 / 缺文件）按面板点名拒绝。
* **整页预检**：画布 spec（页面 / 子图 manifest / 画布文字 / 画布对象线宽）与前端 `lib/preflight.ts buildSpec` 同口径，
  判据仍是 `engine/preflight.run`（问题面板同一份）。严格同源对：`preflight.ts` 的 `buildSpec` ↔ 本模块 `canvas_spec`
  （看护 `tests/test_layout_export.py` 的 spec 用例；前端侧还没有对拍金向量，登记见 `docs/rules/repo/same-origin-pairs.md`）。

纯标准库 + 引擎内模块；rendercore / mathtypeset 只在用到时才 import（与 `layoutannotate.preview` 同一纪律）。
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import agentobjects, drawingreview, layoutannotate as la, preflight

#: 桌面导出对话框「PDF 选项」的四个开关（`exportreq.ExportRequest` 同名字段；缺省全开，12-05 维护者「全部都默认启用」）
PDF_OPTIONS = (
    "pdf_panel_layers",
    "pdf_panel_bookmarks",
    "pdf_annotation_layer",
    "pdf_text_attachment",
)

#: 宿主入口认的格式。EPS 与桌面一样画布范围没有（`rendercore.job` 报稳定码 `eps_not_for_canvas`），照实写进回包而不是拒绝请求
FORMATS = ("pdf", "tiff", "png", "svg", "eps")

#: 有这些键的子图要前端校验过的请求字段才画得对（计算图表 / 已采用的来源）：这里没有等价实现、也不该猜。
#: `figureSnapshot` **不在其内**——它是每张跑过脚本的图都带的输出归档收据，是否「此刻有效」由 `layoutannotate.panel_script` 判
_UNSUPPORTED_PANEL_KEYS = tuple(
    k
    for k in drawingreview._UNRENDERABLE_PANEL_KEYS  # noqa: SLF001 — 与看图修正同一份清单，不另抄
    if k != "figureSnapshot"
)


def static_kind(panel: dict) -> str:
    """没有脚本、没有 override 的磁盘子图在预检里的 kind（`raster` / `pdf`）。

    严格同源对：前端 `web/src/lib/exportRoute.ts legacyEmbedsDiskBitmap`——文件种类走 `exportroute.panel_file_kind`
    （不再自己数后缀），引用了历史快照的面板由归档出图、不嵌磁盘位图。向量 `tests/golden/layout_spec_vectors.json`。"""
    from . import svgstore

    if panel.get("figureOrigin") is not None:
        return "pdf"
    if panel.get("figureSnapshot") is not None:
        try:
            svgstore.validate_reference(panel.get("figureSnapshot"))
            return "pdf"
        except ValueError:
            pass
    return disk_kind(panel)


def disk_kind(panel: dict) -> str:
    """磁盘原件本身的 kind（`raster` / `pdf`），只看文件种类（`exportroute.panel_file_kind`）。

    插件侧 `StaticSourceResolver` 永远交付磁盘文件、不加载快照 / 历史出处，所以 `classify_panels` 按**实际交付的来源**分类：
    带快照的磁盘 PNG 在这里仍是位图，预检的 DPI 判据不能绕过。"""
    from . import exportroute

    return (
        "raster"
        if exportroute.panel_file_kind(str(panel.get("fileId") or "")) == exportroute.KIND_RASTER
        else "pdf"
    )


class LayoutExportError(Exception):
    """整页导出 / 预检进行不下去：`code` 是闭集稳定码，`detail` 是结构化事实（给桥原样放进 BridgeError）。"""

    def __init__(self, code: str, message: str = "", **detail: Any) -> None:
        super().__init__(message or code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class PanelPlan:
    """一张（可见）子图这次怎么来：`measured`（worker 现画的 PDF）/ `static`（磁盘原件）/ `refused`（交付不了，`why` 是原因码）。"""

    id: str
    file_id: str
    name: str
    how: str
    why: str | None = None
    pdf: Path | None = None
    kind: str = "pdf"  # preflight 的 kind：位图 / 矢量


def _panels(canvas: dict) -> list[dict]:
    return la._figure_panels(canvas)  # noqa: SLF001 — 与 `tavotto_layout_scene` 同一份「可见子图」


def classify_panels(
    canvas: dict,
    root: str | Path,
    pdfs: dict[str, str],
    unmeasured: dict[str, str],
) -> list[PanelPlan]:
    """每张可见子图 → `PanelPlan`。

    `pdfs`：子图对象 id → 量它时导出的 PDF；`unmeasured`：子图对象 id → 量不了的原因码（`PanelUnavailable.code`）。
    顺序 = 画布上的顺序。静态源在这里就验一遍（`StaticSourceResolver`：路径不逃出项目根、文件在、类型支持）。"""
    from ..rendercore import sources as rc_sources

    resolver = rc_sources.StaticSourceResolver(Path(root))
    out: list[PanelPlan] = []
    for o in _panels(canvas):
        pid = str(o.get("id") or "")
        fid = o.get("fileId")
        name = str(o.get("name") or fid or pid)
        if not isinstance(fid, str) or not fid:
            out.append(PanelPlan(pid, "", name, "refused", why="panel_no_file"))
            continue
        bad = next((k for k in _UNSUPPORTED_PANEL_KEYS if o.get(k)), None)
        if bad is not None:
            out.append(PanelPlan(pid, fid, name, "refused", why=f"panel_{bad}"))
        elif pid in pdfs:
            out.append(PanelPlan(pid, fid, name, "measured", pdf=Path(pdfs[pid])))
        else:
            why = unmeasured.get(pid) or "unmeasured"
            if why == "no_script" and not o.get("overrides"):
                try:
                    resolver.resolve({"id": fid})
                except rc_sources.SourceError as exc:
                    out.append(PanelPlan(pid, fid, name, "refused", why=exc.code))
                    continue
                kind = disk_kind(o)  # 实际交付的是磁盘文件，不是 static_kind 的「快照由归档出图」
                out.append(PanelPlan(pid, fid, name, "static", kind=kind))
            else:
                out.append(PanelPlan(pid, fid, name, "refused", why=why))
    return out


def unfaithful_objects(canvas: dict) -> list[dict]:
    """画布里**逐个**换不成忠实载荷的对象：`[{object, type, reason}]`（判据就是 `drawingreview.unfaithful_reason`，逐对象各问一次）。"""
    out: list[dict] = []
    for o in canvas.get("objects") or []:
        if not isinstance(o, dict):
            continue
        reason = drawingreview.unfaithful_reason([o])
        if reason is not None:
            out.append(
                {
                    "object": str(o.get("id") or ""),
                    "type": str(o.get("type") or ""),
                    "reason": reason,
                }
            )
    return out


def refusals(canvas: dict, plans: list[PanelPlan]) -> list[dict]:
    """这页**不能忠实交付**的原因清单（空 = 可以导），逐项点名 id 与类型。
    每项 `{code, object, type, reason, ...}`：`unfaithful`（某个对象桌面才画得对）/ `panel`（某张子图没有可用的源，另带 `panel` 与 `name`）。

    TODO(ADR 0248 第 1 期后续)：完整移植前端 `exportPayload.toExportObjects`（剪切蒙版 / 路径文字 / 渐变 / chart 面板）之后，
    这里的整页拒绝改为按对象忠实导出；在那之前宁可点名拒绝，也不静默裁掉不支持的对象。"""
    out: list[dict] = [{"code": "unfaithful", **u} for u in unfaithful_objects(canvas)]
    for p in plans:
        if p.how == "refused":
            out.append(
                {
                    "code": "panel",
                    "object": p.id,
                    "type": "panel",
                    "panel": p.id,
                    "name": p.name,
                    "reason": p.why,
                }
            )
    return out


def export_objects(canvas: dict, *, bookmarks: bool) -> list[dict]:
    """画布（文档形态）→ 导出载荷（z 序、隐藏的不发）。调用方先过 `refusals`；这里换不成载荷的对象抛 `LayoutExportError("unfaithful")`。

    子图的 `id` 保持**子图对象 id**（同一张图放两次、各带不同改动时各取各的源，与 `layoutannotate.preview` 同一约定）；
    `bookmark_title` 取子图名（`bookmarks` 开着时，PDF 书签 / 图层的标题）。"""
    out: list[dict] = []
    for o in canvas.get("objects") or []:
        if not isinstance(o, dict) or o.get("hidden"):
            continue
        try:
            if o.get("type") == "panel":
                e = la._panel_payload(o)  # noqa: SLF001
                if o.get("overrides"):
                    e["overrides"] = o["overrides"]
                if bookmarks and o.get("name"):
                    e["bookmark_title"] = str(o["name"])
                out.append(e)
            else:
                out += agentobjects.to_export_objects([o])
        except (KeyError, TypeError, ValueError) as exc:
            raise LayoutExportError(
                "unfaithful",
                "有对象换不成导出载荷",
                reason="unconvertible_object",
                object=str(o.get("id") or ""),
            ) from exc
    return out


def resolver(root: str | Path, plans: list[PanelPlan]):
    """`rendercore.plan` 要的源解析器：按子图对象 id 取冻结源（量出来的 PDF / 磁盘原件）。"""
    from ..rendercore import sources as rc_sources

    static = rc_sources.StaticSourceResolver(Path(root))
    by_id = {p.id: p for p in plans}

    class _Plans:
        def resolve(self, obj: dict):
            p = by_id.get(str(obj.get("id", "")))
            if p is None or p.how == "refused":
                raise rc_sources.SourceError(
                    "source_missing",
                    "子图没有可用的源",
                    {"figure": str(obj.get("id", ""))},
                )
            if p.how == "measured":
                assert p.pdf is not None
                return rc_sources.FrozenSource(
                    artifact=rc_sources.static_artifact(p.pdf, p.id), path=p.pdf
                )
            return static.resolve({"id": p.file_id})

    return _Plans()


def math_layouts(objects: list[dict], root: str | Path) -> dict:
    """标注公式的排版结果（与桌面导出同一个 `mathtypeset.layouts_for`；没有公式不起子进程）。"""
    from . import mathtypeset

    return mathtypeset.layouts_for(list(objects), root)


def export_spec(
    canvas: dict,
    objects: list[dict],
    *,
    formats: list[str],
    dpi: int,
    stem: str,
    pdf_options: dict[str, bool] | None = None,
    proof: bool = True,
) -> dict:
    """交给 `exportjob.prepare` 的请求（`scope=canvas`，旧契约命名：`<stem>_<MMDD_HHMMSS>.<ext>`，与 `tavotto_export` 一致）。

    PDF 选项只在要 PDF 时传（`exportreq.normalize` 对「没要 PDF 却开着 PDF 选项」报 `bad_request`）；缺省全开。"""
    page = la._page(canvas)  # noqa: SLF001
    spec: dict[str, Any] = {
        "scope": "canvas",
        "formats": formats,
        "stem": stem,
        "dpi": dpi,
        "proof": bool(proof),
        "canvas": {"page_w_mm": page["w"], "page_h_mm": page["h"], "objects": objects},
    }
    if "pdf" in formats:
        opts = {k: True for k in PDF_OPTIONS}
        opts.update(pdf_options or {})
        spec.update({k: bool(v) for k, v in opts.items()})
    return spec


# ------------------------------------------------------------------ 整页预检的画布 spec（↔ `preflight.ts buildSpec`）

#: 画布文字没设过字体时生效的族（`lib/typography.CANVAS_TEXT_DEFAULT_FAMILY`；已有同名常量在 `layoutarrangeapply`）
CANVAS_TEXT_FAMILIES = ("serif", "sans-serif", "monospace")
CANVAS_TEXT_DEFAULT_FAMILY = "serif"


def _num(v: object, default: float = 0.0) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def _rotation(o: dict) -> int:
    """面板的 90° 档旋转（`types/document.panelRotation`）。"""
    return int(((round(_num(o.get("rotation")) / 90) % 4) + 4) % 4) * 90


def _rect(o: dict) -> list[float]:
    """对象在页面上**真正占的**轴对齐包围盒（`preflight.ts buildSpec` 里的 `rect`：文字 / 箭头 / 形状可带任意角度 `rotationDeg`，绕框中心）。"""
    x, y, w, h = (_num(o.get(k)) for k in ("x", "y", "w", "h"))
    deg = _num(o.get("rotationDeg"))
    if not deg:
        return [x, y, w, h]
    rad = math.radians(deg)
    c, s = abs(math.cos(rad)), abs(math.sin(rad))
    nw, nh = w * c + h * s, w * s + h * c
    return [x + (w - nw) / 2, y + (h - nh) / 2, nw, nh]


def _full_size(o: dict) -> tuple[float, float]:
    """内容未裁剪时的完整显示尺寸（`types/document.panelFullSize`）。"""
    w, h = _num(o.get("w")), _num(o.get("h"))
    if _rotation(o) in (90, 270):
        w, h = h, w
    crop = o.get("crop") if isinstance(o.get("crop"), dict) else None
    cw = _num(crop.get("w"), 1.0) if crop else 1.0
    ch = _num(crop.get("h"), 1.0) if crop else 1.0
    return (w / cw if cw else w), (h / ch if ch else h)


def panel_scale(o: dict) -> float:
    """面板的最终缩放比 = 整图显示宽 / 原生宽（`preflight.ts panelScale`）。"""
    native = _num(o.get("nativeW"))
    if not native:
        return 1.0
    return _full_size(o)[0] / native


def _figure_rect(o: dict) -> list[float]:
    """整张图（未裁剪）在页面上的矩形（`elementGeom.panelFullRect`）；`rect_mm` 是可见框，裁剪过的面板两者不同。"""
    full_w, full_h = _full_size(o)
    w, h = _num(o.get("w")), _num(o.get("h"))
    cw, ch = (h, w) if _rotation(o) in (90, 270) else (w, h)
    crop = o.get("crop") if isinstance(o.get("crop"), dict) else None
    left = (w - cw) / 2 + (-_num(crop.get("x")) * full_w if crop else 0.0)
    top = (h - ch) / 2 + (-_num(crop.get("y")) * full_h if crop else 0.0)
    return [_num(o.get("x")) + left, _num(o.get("y")) + top, full_w, full_h]


def canvas_stroke_pt(o: dict) -> float | None:
    """画布对象画得出的描边宽度（pt）；没有描边（关掉 / 全透明 / 不是能描边的类型）回 None（`preflight.ts canvasStrokePt`）。
    描边渐变全透明的情形（前端多一条判据）这里按「读得到线宽」算：渐变只有 Agent / 桌面写得出，且只会多报一条线宽下限。"""
    typ = o.get("type")
    if typ == "arrow":
        on = True
    elif typ == "shape":
        from ..rendercore import geometry

        on = o.get("shape") in geometry.STROKE_ONLY_SHAPES or o.get("stroke") is not False
    elif typ == "path":
        on = o.get("stroke") is not False
    else:
        return None
    op = o.get("strokeOpacity")
    if not on or (isinstance(op, (int, float)) and not isinstance(op, bool) and op <= 0):
        return None
    pt = o.get("strokePt")
    if isinstance(pt, (int, float)) and not isinstance(pt, bool) and math.isfinite(pt) and pt > 0:
        return float(pt)
    return None


def run_canvas_preflight(spec: dict, profile: dict) -> list[dict]:
    """整页预检：与画布「问题」面板（`preflight.ts::runSpec`，干涉恒开）同一份输出。

    放在引擎侧而不是插件桥里：本模块只在带整页导出的引擎里有，`run(..., with_interference=)`
    在这些引擎里一定存在；桥对更早的引擎仍只按 id 过滤、不传这个参数。
    """
    return preflight.run(spec, profile, with_interference=True)


def canvas_spec(
    canvas: dict,
    plans: list[PanelPlan],
    manifests: dict[str, dict | None],
    *,
    render_errors: dict[str, str] | None = None,
) -> dict:
    """画布 → `preflight.run` 的 spec（`preflight.ts buildSpec` 的 Python 同口径）。

    `manifests`：子图对象 id → 量它时导出的 `draw_manifest`（没量到 = 没有）；没有 manifest 的矢量子图由 `preflight.run`
    落到 `panel-text-not-verifiable`（not_verifiable），**不是通过**。`render_errors`：子图对象 id → 量不出来的原因码
    （桌面的「渲染失败」那条，`render-error`）。"""
    by_id = {p.id: p for p in plans}
    errors = render_errors or {}
    objs = [o for o in canvas.get("objects") or [] if isinstance(o, dict)]
    page = la._page(canvas)  # noqa: SLF001
    margin = (canvas.get("page") or {}).get("margin")
    panels = []
    for o in objs:
        if o.get("type") != "panel":
            continue
        pid = str(o.get("id") or "")
        plan = by_id.get(pid)
        crop = o.get("crop") if isinstance(o.get("crop"), dict) else None
        spec: dict[str, Any] = {
            "id": pid,
            "name": str(o.get("name") or o.get("fileId") or ""),
            "kind": plan.kind if plan is not None else "pdf",
            "rect_mm": _rect(o),
            "scale": panel_scale(o),
            "manifest": manifests.get(pid),
            "px_w": o.get("pxW") if isinstance(o.get("pxW"), (int, float)) else None,
            # 文件不在 = 缺失（桌面是「素材表里没有」）；量不出来 = 渲染失败。两者区分开，免得把「查不了」说成「没问题」
            "missing": plan is not None and plan.how == "refused" and plan.why == "source_missing",
            "stale": False,
            "render_error": errors.get(pid),
            "unapplied_overrides": 0,
            "hidden": bool(o.get("hidden")),
        }
        # 用户确认的图类（`preflight.ts rasterKindFact`：`rasterKind` 在闭集内 → `{status, basis: "user"}`，否则不写这个键）。
        # 素材上自动识别的图类（`basis: "auto"`，只喂一条建议级提示）要读像素缓存，本入口不带：见模块说明
        if o.get("rasterKind") in preflight.RASTER_KIND_FLOOR_KEYS:
            spec["raster_kind"] = {"status": o["rasterKind"], "basis": "user"}
        if crop:
            spec["figure_rect_mm"] = _figure_rect(o)
        if _rotation(o) != 0 or o.get("flipH") or o.get("flipV"):
            spec["transformed"] = True
        panels.append(spec)
    texts = []
    for o in objs:
        if o.get("type") != "text":
            continue
        fam = o.get("fontFamily")
        texts.append(
            {
                "id": str(o.get("id") or ""),
                "text": str(o.get("text") or ""),
                "size_pt": _num(o.get("sizePt")),
                "bold": bool(o.get("bold")),
                "font_family": fam if fam in CANVAS_TEXT_FAMILIES else CANVAS_TEXT_DEFAULT_FAMILY,
                **({"interpretation": o["interpretation"]} if o.get("interpretation") else {}),
                **({"text_format": o["textFormat"]} if o.get("textFormat") else {}),
                "rect_mm": _rect(o),
                "hidden": bool(o.get("hidden")),
            }
        )
    objects = []
    for o in objs:
        stroke = canvas_stroke_pt(o)
        objects.append(
            {
                "id": str(o.get("id") or ""),
                "type": str(o.get("type") or ""),
                "rect_mm": _rect(o),
                "hidden": bool(o.get("hidden")),
                **({"stroke_pt": stroke} if stroke is not None else {}),
            }
        )
    return {
        "page": {
            "w_mm": page["w"],
            "h_mm": page["h"],
            "margin_mm": _num(margin),
        },
        "panels": panels,
        "texts": texts,
        "objects": objects,
    }


# ---------------------------------------------------------------- 整页预检回包（插件与内置助手同一份）

#: 子图量不出来的原因里属于「渲染失败」（桌面的 `render-error`）：其余（冻结 / 没有脚本 / R 捕获）是「查不了」，落 not_verifiable
RENDER_FAILURES = ("open_failed", "export_failed")


def skipped_checks(canvas: dict) -> list[str]:
    """整页预检里**没有核**的几类（认得的输入要么兑现、要么明说）：桌面问题面板有、这条入口还没接的判据"""
    objs = [o for o in canvas.get("objects") or [] if isinstance(o, dict) and not o.get("hidden")]
    texts = [o for o in objs if o.get("type") == "text"]
    skipped = []
    if any(o.get("textFormat") == "latex" for o in texts):
        skipped.append("math_typeset")  # 公式能不能排出来
    if any(o.get("sourceFont") for o in texts):
        skipped.append("source_font")  # 原图字体在本机是否可用
    return skipped


def raster_export_issues(profile: dict, formats: list[str], dpi: float) -> list[dict]:
    """「这次导出请求本身」带来的检查项：位图格式的 dpi 够不够规范（`preflight.run` 判的是面板素材）。

    插件侧 `bridge.export_raster_issues` 是同一判据（插件要兼容旧引擎，不能调这里），对拍见 `tests/test_agent_export_reference.py`。"""
    from . import profiles

    raster = {
        str(f).lower() for f in ((profile.get("preferred_formats") or {}).get("raster") or ())
    }
    hit = [f for f in formats if f in raster]
    try:
        min_dpi, got = float(profile.get("min_raster_dpi") or 0), float(dpi)
    except (TypeError, ValueError):
        return []
    if not hit or not min_dpi or got >= min_dpi:
        return []
    return [
        {
            "id": "raster-dpi",
            "severity": profiles.severity_of(profile, "raster-dpi"),
            "text": f"导出 {'/'.join(hit)} 用的 {got:g}dpi 低于规范的 {min_dpi:g}dpi",
            "message": {
                "key": "exportRasterDpi",
                "params": {"formats": "/".join(hit), "dpi": f"{got:g}", "min": f"{min_dpi:g}"},
            },
            "object_ids": [],
            "gids": [],
            "detail": {"dpi": got, "min_dpi": min_dpi, "formats": hit},
        }
    ]


def preflight_report(
    state: Any,
    profile: dict,
    *,
    stamp: dict,
    amend: Callable[[list[dict]], None],
    object_label: Callable[[dict], str],
    blocking_note: str,
) -> dict:
    """整页预检回包：画布 spec → `preflight.run`（问题面板同一份判据）+ 调用方补的检查项（`amend`，如这次导出的 dpi）。

    `state` 带 `layout / canvas / revision / plans / manifests / opened`。`object_label` / `blocking_note` 是调用方给模型看的措辞。"""
    render_errors = {
        p.id: p.why for p in state.plans if p.how == "refused" and p.why in RENDER_FAILURES
    }
    spec = canvas_spec(state.canvas, state.plans, state.manifests, render_errors=render_errors)
    issues = run_canvas_preflight(spec, profile)
    # 桌面才画得对的对象：不悄悄跳过，逐个点名列进「无法核验」（导出会因同一批对象整页拒绝）
    for u in unfaithful_objects(state.canvas):
        issues.append(
            {
                "id": "layout-object-not-exportable",
                "severity": "not_verifiable",
                "text": f"{object_label(u)}：插件入口暂不能导出，也没有按桌面口径检查",
                "object_ids": [u["object"]],
                "gids": [],
                "detail": {"type": u["type"], "reason": u["reason"]},
            }
        )
    amend(issues)
    summary = preflight.summarize(issues)
    out = {
        "ok": True,
        "layout": state.layout,
        "canvas_id": state.canvas.get("id"),
        "revision": state.revision,
        "profile": stamp,
        "page_mm": spec["page"],
        "panels": [
            {
                "id": p.id,
                "name": p.name,
                "source": p.how,
                **({"why": p.why} if p.why else {}),
                "verified": state.manifests.get(p.id) is not None
                or (p.how == "static" and p.kind == "raster"),
            }
            for p in state.plans
        ],
        "errors": summary["errors"],
        "warnings": summary["warnings"],
        "not_verifiable": summary["not_verifiable"],
        "suggestions": summary["suggestions"],
        "counts": summary["counts"],
        "blocking": summary["blocking"],
        # 与单图预检同一条口径：要用户点头 = 有 error 或有无法核验项
        "needs_confirm": bool(summary["blocking"] or summary["not_verifiable"]),
        "skipped_checks": skipped_checks(state.canvas),
        "opened_sessions": state.opened,
    }
    if profile.get("journal_ref"):
        out["journal_ref"] = profile["journal_ref"]
    out["report"] = format_preflight(out, issues, blocking_note)
    return out


def format_preflight(out: dict, issues: list[dict], blocking_note: str) -> str:
    head = f"《{out['profile'].get('label') or out['profile'].get('profile_id')}》 · 排版「{out['layout']}」"
    lines = [head, f"页面 {out['page_mm']['w_mm']:g}×{out['page_mm']['h_mm']:g} mm"]
    if not issues:
        lines.append("✓ 全部通过")
    label = {
        "error": "✗ 阻断",
        "warn": "! 警告",
        "not_verifiable": "? 无法核验",
        "suggestion": "· 建议",
    }
    for level in ("error", "warn", "not_verifiable", "suggestion"):
        group = [i for i in issues if i["severity"] == level]
        if not group:
            continue
        lines.append("")
        lines.append(f"{label[level]}（{len(group)}）")
        for issue in group:
            where = "、".join(issue["gids"][:4]) or "、".join(issue["object_ids"][:4])
            lines.append(f"  - {issue['text']}" + (f"  [{where}]" if where else ""))
    if out["skipped_checks"]:
        lines.append("")
        lines.append(
            "这次没核的项（本入口暂未接入，不代表通过）：" + "、".join(out["skipped_checks"])
        )
    if out["blocking"]:
        lines.append("")
        lines.append(blocking_note)
    return "\n".join(lines)
