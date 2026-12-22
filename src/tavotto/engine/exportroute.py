"""导出来源成为值（#1209 / A2）：「这次导出里这张图用哪份来源」只在这里回答。

纯标准库、纯函数、导出前、不执行、不读文件——调用方（`app.py`）把事实（有无脚本、是不是 runtime、
发给后端的 overrides）收齐传进来。两个层面的使用者读同一份判据：

* **执行路径**：`wants_execution()` 是 `app._resolve_panel_source`、`app._export_produce_original` 的
  `execution_source`、`rendercore.sources.needs_execution` 共用的唯一谓词。加选格式不改变来源。
* **发布**：`build_route()` 给 `/api/export/validate` 的 `route`——每个面板、每种所选格式的做法
  （`copy` 原件逐字复制 / `convert` 同一份原件转换 / `redraw` 脚本重画）或逐项不可用及原因码。

「只回事实、不做决定」：route 不拦导出；没有基准证明的格式（SVG 素材的 eps 要字节绑定、静态 PDF 的 svg 要配对快照）
写进 `conditions`，真实裁决仍在导出路径（`exportjob.enforce_one_basis` 等）。
与前端 `web/src/lib/exportRoute.ts` 的 `embedsDiskBitmap` 的严格同源对由
`tests/golden/export_route_vectors.json` 看护（`tests/test_export_route_vectors.py` 两个范围各对一遍）。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

SCOPE_ORIGINAL = "original"
SCOPE_CANVAS = "canvas"

#: 面板文件种类（由后缀 / id 前缀得出，调用方传入）。
KIND_RASTER, KIND_PDF, KIND_SVG, KIND_RUNTIME = "raster", "pdf", "svg", "runtime"


def panel_file_kind(rel_id: str) -> str:
    """素材 id → 文件种类：全产品唯一的判法（桌面 `app._panel_file_kind`、整页预检 `layoutexport` 都调它）。

    runtime 前缀 → runtime；`.pdf` → pdf；`.svg` → svg；其余一律 raster（与前端 `PanelObject.fileKind` 同源）。"""
    from pathlib import Path

    from . import runtimeasset
    from .project_refresh import SVG_EXT

    if runtimeasset.is_runtime_id(rel_id):
        return KIND_RUNTIME
    suffix = Path(rel_id).suffix.lower()
    if suffix == ".pdf":
        return KIND_PDF
    if suffix in SVG_EXT:
        return KIND_SVG
    return KIND_RASTER


#: 来源：磁盘原件 / 由当次 worker 现画 / 现画不了（画布范围：要现画却没有脚本）。
SOURCE_DISK, SOURCE_REDRAW, SOURCE_UNAVAILABLE = "disk", "redraw", "unavailable"
#: 面板带保存时的 Figure 快照引用且本来要现画：不跑脚本，加载持久化的快照；引用过期则拒绝导出。
SOURCE_SNAPSHOT = "snapshot"
#: 计算图表的完整场景：声明式模型/绑定，不执行用户脚本；具体格式能力由真实 producer 核验。
SOURCE_DECLARATIVE = "declarative"

#: 一种格式的做法。
HOW_COPY, HOW_CONVERT, HOW_REDRAW, HOW_UNAVAILABLE = "copy", "convert", "redraw", "unavailable"

#: 只在这里出现的原因码（其余沿用导出路径本来就用的稳定码）。
REASON_SOURCE_NEEDS_EXECUTION = "source_needs_execution"
REASON_EPS_NOT_FOR_CANVAS = "eps_not_for_canvas"
REASON_EPS_NEEDS_SCRIPT = "eps_needs_script"
REASON_SCRIPT_NOT_FOR_CANVAS = "script_export_not_for_canvas"
REASON_SCRIPT_NO_SCRIPT = "script_export_no_script"
REASON_SVG_SOURCE_UNSUPPORTED = "svg_source_unsupported"
REASON_SVG_ASSET_UNSUPPORTED = "svg_asset_export_unsupported"

#: `conditions`：route 给不出、要导出时才核的前提。
COND_LIVE_FIGURE = "live_figure"
COND_DISK_SOURCE_MATCH = "disk_source_match"
COND_SVG_ASSET_BINDING = "svg_asset_binding"
COND_FIGURE_SNAPSHOT = "figure_snapshot"


def wants_execution(*, runtime: bool, overrides: Sequence[Any] | None) -> bool:
    """runtime 素材与带 override（含用户选中的重画帧）的面板需要 worker 现画。

    与有没有脚本无关——脚本是否存在由调用方的处置决定（原图范围退回磁盘文件、画布范围报
    `source_needs_execution`）。
    """
    return bool(runtime) or bool(overrides)


def executes_from_snapshot(*, has_reference: bool) -> bool:
    """面板带了快照引用时优先加载快照，不跑脚本、不看有无脚本。"""
    return bool(has_reference)


def panel_route(
    *,
    scope: str,
    formats: Sequence[str],
    file_kind: str,
    overrides: Sequence[Any] | None,
    has_script: bool,
    has_snapshot: bool = False,
    has_chart: bool = False,
) -> dict:
    """一个面板的 route：`{source, embeds_disk_bitmap, formats: {fmt: {how, reason?, conditions?}}}`。

    `overrides` 是**该范围实际发给后端的**那份（原图范围已过受守卫 PNG 的守卫；画布范围原样）。
    """
    runtime = file_kind == KIND_RUNTIME
    canvas = scope == SCOPE_CANVAS
    svg_asset = file_kind == KIND_SVG
    executes = wants_execution(runtime=runtime, overrides=overrides)
    # 计算图表由声明式模型出图，不提供「改后脚本」（与 main 的语义一致）
    can_draw = (runtime or has_script) and not has_chart
    if has_chart:
        source = SOURCE_DECLARATIVE
    elif executes_from_snapshot(has_reference=has_snapshot):
        source = SOURCE_SNAPSHOT
    elif svg_asset and not overrides:
        # Unedited SVG's basis is always its frozen disk bytes. EPS may only
        # consume an existing byte-bound Figure; it does not rerun this source.
        source = SOURCE_DISK
    elif not executes:
        source = SOURCE_DISK
    elif can_draw:
        source = SOURCE_REDRAW
    elif canvas:
        source = SOURCE_UNAVAILABLE
    else:
        source = SOURCE_DISK  # 原图范围：没有脚本，退回磁盘文件
    static_svg_asset = svg_asset and not has_chart and not overrides and not has_snapshot
    unedited_svg_asset = static_svg_asset and not canvas
    out: dict[str, dict] = {}
    for fmt in formats:
        out[fmt] = _format_route(
            fmt,
            source=source,
            file_kind=file_kind,
            canvas=canvas,
            static_svg_asset=static_svg_asset,
            unedited_svg_asset=unedited_svg_asset,
            has_script=can_draw,
            has_snapshot=has_snapshot,
        )
    if source == SOURCE_SNAPSHOT or (
        source == SOURCE_DISK and file_kind == KIND_PDF and has_snapshot
    ):
        # 引用核验发生在任何一种格式开始之前（`_execution_source` / 静态 PDF 的快照加载），对不上整次作业被拒：
        # 是这个面板**所有**格式的前提，不是某个格式分支的事
        for entry in out.values():
            entry.setdefault("conditions", [])
            if COND_FIGURE_SNAPSHOT not in entry["conditions"]:
                entry["conditions"].insert(0, COND_FIGURE_SNAPSHOT)
    # EPS 能不能给——**不论用户这次勾没勾**：对话框要在勾之前就说清楚这个选项可不可用（禁用并说原因）。
    # EPS offer 与是否勾选无关；声明式场景可尝试转换，其余沿旧脚本/快照事实。
    offers = {
        "eps": out["eps"]
        if "eps" in out
        else _format_route(
            "eps",
            source=source,
            file_kind=file_kind,
            canvas=canvas,
            static_svg_asset=static_svg_asset,
            unedited_svg_asset=unedited_svg_asset,
            has_script=can_draw,
            has_snapshot=has_snapshot,
        ),
        # 修改后的脚本（ADR 0171）：与格式无关，只看是不是单张图、有没有脚本
        "script": (
            _unavailable(REASON_SCRIPT_NOT_FOR_CANVAS)
            if canvas
            else ({"how": HOW_REDRAW} if can_draw else _unavailable(REASON_SCRIPT_NO_SCRIPT))
        ),
    }
    return {
        "source": source,
        "embeds_disk_bitmap": file_kind == KIND_RASTER and source == SOURCE_DISK,
        "formats": out,
        "offers": offers,
    }


def _unavailable(reason: str) -> dict:
    return {"how": HOW_UNAVAILABLE, "reason": reason}


def _format_route(
    fmt: str,
    *,
    source: str,
    file_kind: str,
    canvas: bool,
    static_svg_asset: bool,
    unedited_svg_asset: bool,
    has_script: bool,
    has_snapshot: bool,
) -> dict:
    if source == SOURCE_DECLARATIVE:
        if fmt == "eps" and canvas:
            return _unavailable(REASON_EPS_NOT_FOR_CANVAS)
        # An offer is permission to attempt conversion of the same complete
        # scene, not proof that PS can express its paints or that a source ref
        # is valid. Those facts remain owned by the actual producer/resolver.
        return {"how": HOW_CONVERT}
    if fmt == "eps":
        if canvas:
            return _unavailable(REASON_EPS_NOT_FOR_CANVAS)
        if not has_script:
            return _unavailable(REASON_EPS_NEEDS_SCRIPT)
        if unedited_svg_asset:
            return {
                "how": HOW_REDRAW,
                "conditions": [COND_SVG_ASSET_BINDING, COND_LIVE_FIGURE],
            }
        # EPS 只取已有的活 Figure（`existing_only`），所有格式组合都不启动 worker。
        conditions = [COND_LIVE_FIGURE]
        if source == SOURCE_DISK and file_kind in (KIND_RASTER, KIND_PDF):
            conditions.append(COND_DISK_SOURCE_MATCH)
        return {"how": HOW_REDRAW, "conditions": conditions}
    if static_svg_asset and canvas:
        # Raw static SVG is its own representation; the producer decides
        # which paints/layouts it can express, independently per format.
        return {"how": HOW_CONVERT}
    if static_svg_asset and fmt != "svg":
        return {"how": HOW_CONVERT}
    if source == SOURCE_SNAPSHOT:
        # 加载持久化快照，不跑脚本；引用过期（与源或编辑对不上）整次导出被拒
        return {"how": HOW_CONVERT}
    if source == SOURCE_UNAVAILABLE:
        return _unavailable(REASON_SOURCE_NEEDS_EXECUTION)
    if fmt == "svg":
        if unedited_svg_asset:
            return {"how": HOW_COPY}
        if source == SOURCE_REDRAW:
            return {"how": HOW_REDRAW}
        if file_kind == KIND_RASTER:
            return {"how": HOW_CONVERT}
        return {"how": HOW_CONVERT, "conditions": [COND_FIGURE_SNAPSHOT]}
    if source == SOURCE_REDRAW:
        return {"how": HOW_REDRAW}
    # 磁盘原件。原图范围：矢量 PDF 整页搬运不重画，位图保源像素网格；画布范围：不论格式都经
    # `rendercore.job.produce` 重新合成页面，没有逐字复制
    copy = fmt == "pdf" and file_kind == KIND_PDF and not canvas
    return {"how": HOW_COPY if copy else HOW_CONVERT}


def build_route(
    *,
    scope: str,
    formats: Sequence[str],
    panels: Iterable[Mapping[str, Any]],
) -> dict:
    """整次导出的 route：`{scope, formats, panels: {panel_id: panel_route}}`。

    `panels` 每项 `{id, file_kind, overrides, has_script, has_snapshot?, has_chart?}`。同 id 的多个实例（画布上同一张图
    摆了几次）只在它们 route 相同时合并；不同就各自带 `#n` 后缀留下来，不替它们裁决。
    """
    result: dict[str, dict] = {}
    for panel in panels:
        route = panel_route(
            scope=scope,
            formats=formats,
            file_kind=str(panel["file_kind"]),
            overrides=panel.get("overrides"),
            has_script=bool(panel.get("has_script")),
            has_snapshot=bool(panel.get("has_snapshot")),
            **({"has_chart": True} if panel.get("has_chart") else {}),
        )
        key = str(panel["id"])
        n = 1
        while key in result and result[key] != route:
            n += 1
            key = f"{panel['id']}#{n}"
        result[key] = route
    return {"scope": scope, "formats": list(formats), "panels": result}
