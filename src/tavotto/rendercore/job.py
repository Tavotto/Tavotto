"""接 `engine.exportjob` 的 `produce` 形状（统一实施包 U06 / U07，ADR 0059 / 0066）。

`exportjob.run(job, produce)` 只要求一个 `produce(job, tmp_dir) -> list[Produced]`；旧 facade 那条路是
`app._export_produce_canvas`。这里给 RenderCore 一条同形的路，**作业生命周期（临时目录 → 原子发布 /
partial / 取消 / 终局字段顺序）一个字不改**，全在 `exportjob` 里。

`scope=canvas`：编译 RenderPlan → 每个面板的冻结源在写入前 `read_frozen()` 读进内存并核 hash（RC-014；写入器
只吃这一份字节）→ `pdfwriter` 把 **Canonical PDF** 写进作业自己的临时目录（RC-015 / 016：中间文件私有）→
要了 PNG / TIFF 时把这份 PDF 交给 render child **栅格化一次**（`renderhost.RenderHost.render(dpi=…)`），
得到一个 `RasterBuffer`，PNG 与 TIFF 从**同一个** buffer 编码（RC-052 / RC-053：同一份字节两个容器；透明背景
= 页面不画底 + child 从全 0 起算，PNG 色型 6 / TIFF ExtraSamples 2 都是 straight alpha；密度 = 请求的 ppi）。
PDF 没要也照样写进临时目录——它是 PNG / TIFF 的唯一来源，不存在「PNG 用另一个 layout 引擎」这条路。
其它格式按 `ir.CAPABILITIES` 逐项报 `format_failed`（error 里带结构化理由），能出的照常交付——`partial`
是 `exportjob` 的既有语义；EPS 报旧路同一个稳定码 `eps_not_for_canvas`（U08 入口审计：老客户端认它）。写入器的 `WriterError`（不支持的操作、源打不开、字节身份不符）与 child 的
`RenderChildError`（超时 / 崩溃 / 预算）同样落到该格式的 `format_failed`，不整页失败、不静默降级、不拿
旧文件冒充。

编译期的事实（缺字、落到 CJK 脸的字符、hidden 被丢）进 `job.warnings`，与旧路 worker 的
warnings 同一个口子——「导出的图和画布上不一样」必须有个说法。

U08 起 `app._export_produce` 把 `scope=canvas` 交给这里（U08 时只在候选被选中时，U10 起默认，ADR 0067 / 0072）：
`sources` 是 `ExecutionSourceResolver`（带 override / runtime 素材由当次 worker 现画并附回执）、`provider` / `host`
来自 `rendercore.facade`（一个进程一份字体注册表、一个 render child）。`host=None` 时用进程级共享的 render child
（`renderhost.shared()`）。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from ..engine import artifactinspect, exportjob, exportreq
from . import BACKEND_NAME, banded, identity, ir, pdfwriter, plan, raster, svgwriter
from .hbshaper import HbFaceProvider
from .renderchild import NativeGrid, grid_density
from .renderhost import RenderChildError, RenderHost
from .sources import SourceError, SourceResolver, read_frozen

#: 一次作业实际消费的冻结源字节总预算（读进内存之前按 `SourceArtifact.size_bytes` 判）。像素预算只管解码后的
#: 位图，管不住「几份很大的 PDF / 压缩得很小的位图」把导出进程挤死（Codex #463 第四轮 P2）。canonical 集合超限
#: 就全作业零读、结构化失败（`export_render_failed` + `source_budget_exceeded`）；仅 SVG 附加源超限时不读 companion，
#: 混合请求仍可交付其它格式。**记账 = 消费的全部源之和 + 最大的那一份**：
#: `read_frozen()` 交出 `bytes` 那一刻同时存在预分配缓冲与结果各一份，峰值多出最大单个源的大小（第六轮 P2）。
SOURCE_BYTES_BUDGET = 512 * 1024 * 1024


def produce(
    job: exportjob.ExportJob,
    tmp_dir: Path,
    *,
    sources: SourceResolver,
    provider: HbFaceProvider,
    host: RenderHost | None = None,
    math: dict | None = None,
    raster_target: raster.OriginalGrid | None = None,
    original_page: bool = False,
    svg_unpaired: set[str] | frozenset[str] = frozenset(),
) -> list[exportjob.Produced]:
    req = job.request
    job.check_cancelled()
    job.trace.mark("compile")
    try:
        # 原图裁剪、翻转等只借用画布的排版。给这张临时页面铺白会永久遮住
        # 来源的 alpha。保留一份无额外底色的矢量场景，位图在栅格化时再按请求铺底。
        scene = replace(req, background=exportreq.BACKGROUND_TRANSPARENT) if original_page else req
        rp = plan.compile_plan(scene, sources=sources, faces=provider, math=math)
    except plan.PlanError as exc:
        # reason 里带上里层的 code（source_* / font_*）：读者据它分类，不必解析文案
        inner = exc.params.get("source_code") or exc.params.get("font_code") or ""
        code = f"{exc.code}:{inner}" if inner else exc.code
        params = {"id": str(exc.params.get("id", "")), "reason": f"{code}: {exc}"}
        if exc.params.get("why"):
            params["why"] = str(exc.params["why"])  # 源不可读的细分（与写入器同一套词，#517）
        if exc.params.get("source_code"):
            params["source_code"] = str(
                exc.params["source_code"]
            )  # 前端据它给出口（缺图 → 重新找到这张图），不解析 reason
        if exc.params.get("figure"):
            params["figure"] = str(exc.params["figure"])  # 面板指向的那个文件 id（相对项目根）
        raise exportreq.ExportRequestError(
            "export_render_failed", f"{exc.params.get('id', '')} 编译失败: {exc}", params
        ) from exc
    except ir.IRError as exc:
        raise exportreq.ExportRequestError(
            "export_render_failed",
            f"IR 不合法: {exc}",
            {"id": exc.path, "reason": f"{exc.code}: {exc}"},
        ) from exc
    for p in rp.problems:
        msg = f"{p['object_id']}: {p['code']} {''.join(p.get('chars', []))}".rstrip()
        if msg not in job.warnings:
            job.warnings.append(msg)
            job.warning_items.append(_warning_item(p, msg))
    for oid in rp.dropped_hidden:
        msg = f"{oid}: hidden"
        if msg not in job.warnings:
            job.warnings.append(msg)
    # 冻结源在写入之前逐个读进内存并核 hash（RC-014）：写入器用的就是这一份字节，不再碰文件。
    # 读前按冻结大小判 sum + max：canonical 超限全作业零读；仅 SVG 超限不读 companion，其它格式可照常。
    wants_svg = exportreq.FORMAT_SVG in req.formats
    svg_only = req.formats == (exportreq.FORMAT_SVG,)
    svg_sources = {
        key: companion
        for key, fs in rp.sources.items()
        if wants_svg and (companion := fs.svg_representation()) is not None
    }
    # PDF / PNG / TIFF 只消费 canonical 源；未请求的 companion 不占内存预算、也不读取。
    frozen_sources = [*rp.sources.values(), *svg_sources.values()]
    svg_source_error: exportreq.ExportRequestError | None = None
    sizes = [int(fs.artifact.size_bytes) for fs in frozen_sources]
    total_bytes = sum(sizes)
    peak_bytes = total_bytes + (max(sizes) if sizes else 0)  # 读最大那份时的瞬时双份
    if peak_bytes > SOURCE_BYTES_BUDGET:
        error = exportreq.ExportRequestError(
            "export_render_failed",
            f"冻结源合计 {total_bytes} 字节（读取峰值 {peak_bytes}），超过预算 {SOURCE_BYTES_BUDGET}",
            {
                "id": "",
                "reason": f"source_budget_exceeded: {peak_bytes} > {SOURCE_BYTES_BUDGET}",
                "source_bytes": total_bytes,
                "peak_bytes": peak_bytes,
                "budget": SOURCE_BYTES_BUDGET,
            },
        )
        base_sizes = [int(fs.artifact.size_bytes) for fs in rp.sources.values()]
        base_peak = sum(base_sizes) + (max(base_sizes) if base_sizes else 0)
        if not wants_svg or svg_only or base_peak > SOURCE_BYTES_BUDGET:
            raise error
        # 只因 companion 超限的混合请求仍可交付其它格式；一个 SVG 字节也不读。
        svg_source_error = error
    files: dict[str, bytes] = {}
    imported_svgs: dict[str, bytes] = {}
    imported_text_svgs: dict[str, bytes] = {}
    for key, fs in rp.sources.items():
        job.check_cancelled()
        try:
            files[key] = read_frozen(fs)
        except SourceError as exc:
            raise exportreq.ExportRequestError(
                "export_render_failed",
                str(exc),
                {"id": fs.artifact.source_id, "reason": f"{exc.code}: {exc}"},
            ) from exc
    if svg_source_error is None:
        for key, fs in svg_sources.items():
            job.check_cancelled()
            try:
                imported_svgs[key] = read_frozen(fs)
            except SourceError as exc:
                error = exportreq.ExportRequestError(
                    "export_render_failed",
                    str(exc),
                    {"id": fs.artifact.source_id, "reason": f"{exc.code}: {exc}"},
                )
                if svg_only:
                    raise error from exc
                svg_source_error = error
                imported_svgs.clear()
                break
    if svg_source_error is None and svg_sources and not req.svg_outline_text:
        # 「保留文字」成品（ADR 0144）：尽力而为，读不到 / 超预算就留在 path 基准，不牵连任何格式。
        # 用户选了「文字转为轮廓」就只用 path 基准，文字版一个字节也不读。
        spent = total_bytes
        for key, fs in rp.sources.items():
            text = fs.svg_text_representation() if key in svg_sources else None
            if text is None:
                continue
            size = int(text.artifact.size_bytes)
            if spent + size + max([*sizes, size]) > SOURCE_BYTES_BUDGET:
                continue
            job.check_cancelled()
            try:
                imported_text_svgs[key] = read_frozen(text)
            except SourceError:
                continue
            spent += size

    width_mm, height_mm = round(req.canvas.page_w_mm, 3), round(req.canvas.page_h_mm, 3)
    produced: list[exportjob.Produced] = []
    plan_half = plan_facts(rp)
    fonts_version = identity.fonts_policy_version()
    # 矢量输出的 render 身份：语义 + 后端 build + 字体政策；没有栅格器、没有像素参数（那是事实）
    vector_render_identity = identity.render_identity(rp.plan_identity, fonts_version=fonts_version)

    def failed(fmt: str, error: str, **params) -> None:
        produced.append(
            exportjob.Produced(
                format=fmt,
                error_code="format_failed",
                error_params={"error": error[:200], **params},
            )
        )

    def failed_svg_gaps(gaps: list[dict]) -> None:
        """SVG 给不出的缺口：面板缺同 Figure 的 SVG 表示时说人话（带图名），技术原文留在 `detail`。"""
        friendly = _svg_panel_gap(rp, gaps, job.warnings, svg_unpaired)
        if friendly is None:
            failed(exportreq.FORMAT_SVG, _gap_text(gaps), unsupported=gaps)
            return
        code, params = friendly
        produced.append(
            exportjob.Produced(
                format=exportreq.FORMAT_SVG,
                error_code=code,
                error_params={**params, "detail": _gap_text(gaps)[:200], "unsupported": gaps},
            )
        )

    # ---- Canonical PDF：一定写（PNG / TIFF 从它出），要了才交付 -------------------------
    job.check_cancelled()
    job.trace.mark("compose", sources=len(rp.sources))
    pdf_tmp = tmp_dir / "out.pdf"
    pdf_facts = None
    pdf_error: pdfwriter.WriterError | None = None
    gaps_pdf = rp.unsupported.get(exportreq.FORMAT_PDF) or []
    if not gaps_pdf:
        try:
            pdf_facts = pdfwriter.write_pdf(
                rp.page,
                pdf_tmp,
                provider,
                files,
                **({"bookmark_titles": rp.pdf_bookmark_titles} if rp.pdf_bookmark_titles else {}),
                **(
                    {"panel_layer_titles": rp.pdf_panel_layer_titles}
                    if rp.pdf_panel_layer_titles
                    else {}
                ),
                **(
                    {"annotation_indices": rp.pdf_annotation_indices}
                    if rp.pdf_annotation_indices
                    else {}
                ),
                **(
                    {"annotation_text": rp.pdf_annotation_text}
                    if rp.pdf_annotation_text is not None
                    else {}
                ),
            )
            for imported in pdf_facts.imported_pages:
                for note in imported.get("native_svg", {}).get("notes", []):
                    message = f"{imported['object_id']}: {note}"
                    if message not in job.warnings:
                        job.warnings.append(message)
        except pdfwriter.WriterError as exc:
            pdf_error = exc
            job.trace.fail("compose", getattr(exc, "code", "") or "writer_error")

    # ---- 栅格：要了 PNG / TIFF 就把 Canonical PDF 交给 render child 栅格一次 --------------
    wants_raster = any(f in exportreq.RASTER_FORMATS for f in req.formats)
    buf: raster.RasterBuffer | None = None
    #: 条带栅格（ADR 0077 P2）时位图已经直接写进了这些临时文件（每一带渲染一次、同时喂给要的容器）
    banded_files: dict[str, Path] | None = None
    raster_error: Exception | None = None
    raster_facts: dict = {}
    if wants_raster and pdf_facts is not None and not _raster_gaps(rp):
        job.check_cancelled()
        job.trace.mark("raster")
        dpi = req.ppi or exportreq.PPI_DEFAULT
        # 计划里的期望像素**独立于渲染器**：按页面尺寸 × dpi 算（与 child 同一 round() 约定），
        # 不抄 child 回来的 buf.width / buf.height——两边同源的话，child 尺寸算错了检查器也会
        # 拿同一对数字互相印证、把错尺寸的位图放行（Codex #476 第二轮 P2）
        planned_px = [
            max(1, int(round(rp.page.width_pt * dpi / 72.0))),
            max(1, int(round(rp.page.height_pt * dpi / 72.0))),
        ]
        render_grid = (planned_px[0], planned_px[1])
        native_grid = None
        if raster_target is not None:
            # 源图像素与留白已确定最终网格。PDFium 读到的页框只有单精度，半像素处
            # 重新推算会偏一行。即使两轴密度不同，也直接按最终网格渲染。
            render_grid = raster_target.size_px
            native_grid = NativeGrid(
                size_px=render_grid, dpi_xy=raster_target.dpi_xy, sampling=raster_target.sampling
            )
            planned_px = list(render_grid)
        h = host if host is not None else _shared_host()
        transparent = req.background == exportreq.BACKGROUND_TRANSPARENT
        try:
            dpi_x, dpi_y = grid_density(float(dpi), native_grid)
            if banded.needs_bands(h, render_grid):
                # 超出单张预算：按行带渲染、边收边写（ADR 0077 P2）；预算以内的照旧整页一次（逐字节同从前）
                banded_files = {
                    fmt: tmp_dir / f"out.{fmt}"
                    for fmt in req.formats
                    if fmt in exportreq.RASTER_FORMATS and not rp.unsupported.get(fmt)
                }
                facts = banded.write_banded(
                    h,
                    pdf_tmp,
                    dpi=float(dpi),
                    size_px=render_grid,
                    native_grid=native_grid,
                    page_size_pt=(rp.page.width_pt, rp.page.height_pt),
                    transparent=transparent,
                    png=banded_files.get(exportreq.FORMAT_PNG),
                    tiff=banded_files.get(exportreq.FORMAT_TIFF),
                )
                raster_facts = {
                    "renderer": "pdfium",
                    "px": facts["px"],
                    "channels": facts["channels"],
                    "dpi": dpi_x,
                    "bands": facts["bands"],
                }
            else:
                buf = h.render(
                    pdf_tmp,
                    dpi=float(dpi),
                    transparent=transparent,
                    page_size_pt=(rp.page.width_pt, rp.page.height_pt),
                    **({"native_grid": native_grid} if native_grid is not None else {}),
                )
                raster_facts = {
                    "renderer": "pdfium",
                    "px": [buf.width, buf.height],
                    "channels": buf.channels,
                    "dpi": buf.dpi,
                }
            raster_render_identity = identity.render_identity(
                rp.plan_identity,
                renderer="pdfium",
                renderer_version=_renderer_version(h),
                fonts_version=fonts_version,
                px=planned_px,  # 与计划半张同一对数（独立于 child 的输出；Codex #476 第二轮）
                ppi=dpi_x,
                ppi_y=dpi_y,
                sampling=raster_target.sampling if raster_target is not None else None,
                transparent=transparent,
            )
        except RenderChildError as exc:
            raster_error = exc
            job.trace.fail("raster", getattr(exc, "code", "") or "render_child_error")
        except (
            OSError,
            ValueError,
        ) as exc:  # 条带写入器落盘失败（卷满 / TIFF 超 4 GiB）：两个位图格式一起失败
            raster_error = exc
            job.trace.fail("raster", type(exc).__name__)

    for fmt in req.formats:
        job.check_cancelled()
        if fmt == exportreq.FORMAT_PDF:
            if gaps_pdf:
                failed(fmt, _gap_text(gaps_pdf), unsupported=gaps_pdf)
            elif pdf_error is not None:
                failed(fmt, str(pdf_error), **pdf_error.params)
            else:
                assert pdf_facts is not None
                produced.append(
                    exportjob.Produced(
                        format=fmt,
                        tmp_path=pdf_tmp,
                        width_mm=width_mm,
                        height_mm=height_mm,
                        vector=True,
                        error_params={
                            "plan_identity": rp.plan_identity,
                            "sha256": pdf_facts.sha256,
                        },
                        manifest={
                            "plan": {
                                **plan_half,
                                "vector": True,
                                "px": None,
                                "render_identity": vector_render_identity,
                            }
                        },
                    )
                )
            continue
        if fmt == exportreq.FORMAT_SVG:
            if svg_source_error is not None:
                failed(fmt, str(svg_source_error), **svg_source_error.params)
                continue
            gaps = rp.unsupported.get(fmt) or []
            if gaps:
                failed_svg_gaps(gaps)
                continue
            tmp = tmp_dir / "out.svg"
            try:
                svg_facts = svgwriter.write_svg(
                    rp.svg_page or rp.page,  # 带组树与名字的那一页只给 SVG（ADR 0208 §七之三）
                    tmp,
                    provider,
                    files,
                    imported_svgs=imported_svgs,
                    imported_text_svgs=imported_text_svgs,
                    text_policy=(
                        svgwriter.TEXT_POLICY_OUTLINES
                        if req.svg_outline_text
                        else svgwriter.TEXT_POLICY_TEXT
                    ),
                )
                svg_vector = artifactinspect.svg_vector(tmp)
            except (svgwriter.WriterError, OSError, ValueError) as exc:
                failed(fmt, str(exc), svg_code=getattr(exc, "code", ""))
                continue
            produced.append(
                exportjob.Produced(
                    format=fmt,
                    tmp_path=tmp,
                    width_mm=width_mm,
                    height_mm=height_mm,
                    vector=svg_vector,
                    manifest={
                        "plan": {
                            **plan_half,
                            "vector": svg_vector,
                            "px": None,
                            "text_policy": svg_facts.text_policy,
                            "text_fallback_runs": svg_facts.text_fallback_runs,
                            **(
                                {"text_kept_elements": svg_facts.imported_text_elements}
                                if req.svg_outline_text and svg_facts.imported_text_elements
                                else {}
                            ),
                            "render_identity": vector_render_identity,
                            "sha256": svg_facts.sha256,
                        }
                    },
                )
            )
            continue
        if fmt in exportreq.RASTER_FORMATS:
            gaps = rp.unsupported.get(fmt) or []
            if gaps:
                failed(fmt, _gap_text(gaps), unsupported=gaps)
            elif pdf_facts is None:
                # Canonical PDF 没写出来：位图不可能从别的东西出（RC-052 must_fail：PNG 用另一个 layout 引擎）
                reason = gaps_pdf or ([pdf_error.params] if pdf_error else [])
                failed(fmt, "Canonical PDF 未写出，位图无从栅格", canonical_pdf=reason)
            elif raster_error is not None:
                failed(fmt, str(raster_error), raster_code=getattr(raster_error, "code", ""))
            else:
                tmp = tmp_dir / f"out.{fmt}"
                if banded_files is not None:
                    tmp = banded_files[fmt]  # 条带：这一格式已经写好
                    px_w, px_h = raster_facts["px"]
                else:
                    assert buf is not None
                    try:
                        if fmt == exportreq.FORMAT_TIFF:
                            raster.write_tiff(buf, tmp)
                        else:
                            tmp.write_bytes(raster.encode_png(buf))
                    except (OSError, ValueError) as exc:  # noqa: PERF203 —— 一个格式挂了不牵连另一个
                        failed(fmt, f"{type(exc).__name__}: {exc}")
                        continue
                    px_w, px_h = buf.width, buf.height
                produced.append(
                    exportjob.Produced(
                        format=fmt,
                        tmp_path=tmp,
                        width_px=px_w,
                        height_px=px_h,
                        width_mm=width_mm,
                        height_mm=height_mm,
                        vector=False,
                        error_params={"plan_identity": rp.plan_identity, **raster_facts},
                        manifest={
                            "plan": {
                                **plan_half,
                                "vector": False,
                                "px": planned_px,
                                "ppi": dpi_x,
                                **({"ppi_y": dpi_y} if dpi_y is not None else {}),
                                "render_identity": raster_render_identity,
                            }
                        },
                    )
                )
            continue
        # EPS（及将来任何没有写入器的格式）：能力表逐项说明
        gaps = rp.unsupported.get(fmt) or [
            {"operation": "format", "reason": f"RenderCore 没有 {fmt} 写入器", "object_id": ""}
        ]
        if fmt == exportreq.FORMAT_EPS:
            # 画布合成给不出 EPS（没有 PostScript 写入器，ADR 0046）：与旧路同一个稳定码
            # `eps_not_for_canvas`（i18n 两侧都有它），不另造一个码让界面认不出（RC-090）；
            # 结构化理由照样带在 params 里
            produced.append(
                exportjob.Produced(
                    format=fmt, error_code="eps_not_for_canvas", error_params={"unsupported": gaps}
                )
            )
            continue
        failed(fmt, _gap_text(gaps), unsupported=gaps)
    return produced


#: 节点表的上限（RC-080）：超过就截断并如实记 `nodes_truncated`——manifest 有界，不是整棵 IR 的转储。
NODES_LIMIT = 512


def plan_facts(rp: plan.RenderPlan) -> dict:
    """ArtifactManifest 的**计划**半张（04 §2：plan / observed / policy 分开）：生产者说它写了什么。
    `text` 是每个 ShapedText 行的用户原文（合成上下标取 ActualText），检查器拿它与抽回来的文字层比；
    `object_boxes` 是画布对象在页面空间的保守包围盒（裁切只对它们判）；`sources` / `execution_receipts`
    是源产物与回执的公开身份（不含路径）。

    U09（ADR 0070 / 0071）再加两段：`receipts`（执行侧源随附的回执公开事实——解释器版本 / 关键包 / 数据绑定
    核对 / 观察完备性，`receipt.public_facts()`）与 `nodes`（RC-079：画布对象 id → 节点种类 → 来源关系，
    id 是画布对象自己的、跨插入 / 重排稳定的语义 id，**不是** PDF object number；外来页只记「来自哪份源」，
    内部 `unknown`，不编造语义；有界 `NODES_LIMIT`）。
    """
    page = rp.page
    lines: list[str] = []
    boxes: list[dict] = []
    # 节点表：一个**画布对象实例**一条。同一个对象编译成组 + 叶子（连续出现在 DFS 里），组开一条、叶子把种类
    # 补进去；同一个 id 再来一个组就是第二个实例（画布上放了两份同一张图），节点 id = 对象 id + 实例序号
    # （`p1.pdf`、`p1.pdf#2`）——序号只数同名对象，中间插别的对象不影响（RC-079）
    nodes: dict[str, dict] = {}
    instances: dict[str, int] = {}
    current: dict[str, str] = {}
    truncated = False
    res_to_source = {
        key: fs.artifact.source_id for key, fs in rp.sources.items()
    }  # resource key → source_id

    def _open_instance(oid: str) -> str | None:
        nonlocal truncated
        n = instances.get(oid, 0) + 1
        instances[oid] = n
        key = oid if n == 1 else f"{oid}#{n}"
        current[oid] = key
        if len(nodes) >= NODES_LIMIT:
            truncated = True
            return None
        nodes[key] = {"id": oid, "node": key, "instance": n, "kind": "group"}
        return key

    for node, _path in ir.walk(page):
        oid = str(getattr(node, "object_id", "") or "")
        if isinstance(node, ir.ShapedText):
            # 不画的段（标注公式的源码，ADR 0152 §七）只在 PDF 文本层里有、SVG 不写：在它那里断开，
            # 期望的只是看得见的字——SVG 与 PDF 两个载体的文字层检查都按这些行找
            parts: list[str] = [""]
            for r in node.runs:
                if r.invisible:
                    parts.append("")
                else:
                    parts[-1] += r.actual_text if r.actual_text is not None else r.cluster_text
            lines.extend(t for t in parts if t.strip())
            leaf = {"kind": "text"}
        elif isinstance(node, (ir.ImportedPage, ir.Image)):
            x, y, w, h = node.rect
            boxes.append({"id": oid, "bbox": [x, y, x + w, y + h]})
            fs = rp.sources.get(node.resource)
            leaf = {
                "kind": "imported_page" if isinstance(node, ir.ImportedPage) else "image",
                "source_id": res_to_source.get(node.resource),
                "origin": fs.artifact.origin if fs is not None else None,
                "receipt_identity": fs.artifact.receipt_identity if fs is not None else None,
                # 外来页内部是什么，IR 不知道也不假装知道（RC-013）
                "internal": node.internal if isinstance(node, ir.ImportedPage) else None,
            }
        elif isinstance(node, ir.Group):
            if oid:
                _open_instance(oid)
            continue
        elif isinstance(node, ir.Path):
            leaf = {"kind": "path"}
        else:
            leaf = {"kind": type(node).__name__.lower()}
        if not oid:
            continue  # 没有画布对象 id 的内部节点（面板的子路径等）不进节点表
        key = current.get(oid)
        placed = leaf["kind"] in ("imported_page", "image")
        entry = nodes.get(key) if key is not None else None
        if key is None or (placed and entry is not None and entry["kind"] == leaf["kind"]):
            # 没有组的裸叶子自己就是一个实例；同一个 id 的第二次**放置**（面板节点不套组）是第二个实例
            key = _open_instance(oid)
            entry = nodes.get(key) if key is not None else None
        if entry is None:
            continue  # 超限：这一实例没登记，`nodes_truncated` 已置上
        if entry["kind"] in ("group", "path") and leaf["kind"] not in ("group", "path"):
            entry.update(leaf)  # 叶子的种类更具体，换掉占位的组 / 路径
    sources = [
        {
            "source_id": fs.artifact.source_id,
            "origin": fs.artifact.origin,
            "kind": fs.artifact.kind,
            "bytes_sha256": fs.artifact.bytes_sha256,
            "receipt_identity": fs.artifact.receipt_identity,
            "patch_hash": fs.artifact.patch_hash,
            **(
                {"render_revision": fs.artifact.render_revision}
                if fs.artifact.render_revision is not None
                else {}
            ),
            **({"svg_sha256": fs.svg.artifact.bytes_sha256} if fs.svg else {}),
        }
        for fs in rp.sources.values()
    ]
    receipts = [dict(fs.receipt) for fs in rp.sources.values() if isinstance(fs.receipt, dict)]
    return {
        "backend": BACKEND_NAME,
        "plan_identity": rp.plan_identity,
        "page_pt": [page.width_pt, page.height_pt],
        "text": lines,
        "object_boxes": boxes,
        "sources": sources,
        "execution_receipts": sorted(
            {s["receipt_identity"] for s in sources if s.get("receipt_identity")}
        ),
        "receipts": receipts,
        "nodes": list(nodes.values()),
        "nodes_truncated": truncated,
    }


def _raster_gaps(rp: plan.RenderPlan) -> list[dict]:
    return [g for fmt in exportreq.RASTER_FORMATS for g in (rp.unsupported.get(fmt) or [])]


#: 渲染计划 problem 里进界面文案的键（`chars` 是字符 / 公式源码，`font` / `reason` 只 `source_font_unavailable` 有）。
_WARNING_ITEM_KEYS = ("code", "object_id", "chars", "font", "reason")


def _warning_item(problem: dict, message: str) -> dict:
    """渲染计划 problem → 导出警告的结构化形态：界面按 `code` + 参数取文案，不显示 `message` 原句。"""
    item = {k: problem[k] for k in _WARNING_ITEM_KEYS if k in problem}
    item["chars"] = [str(c) for c in item.get("chars", [])]
    item["message"] = message
    return item


def _svg_panel_gap(
    rp: plan.RenderPlan, gaps: list[dict], warnings: list[str], unpaired=()
) -> tuple[str, dict] | None:
    """SVG 缺口全是「面板没有同 Figure 的 SVG 表示」时的用户话：`(错误码, 参数)`，否则 None（走通用 `format_failed`）。

    * **全是**脚本现画的图（`origin=execution`）：`svg_figure_unavailable`，`reason` 是 worker 给的原因（若有）；
    * 静态 PDF / 位图，或两种来源混在一起：`svg_source_unsupported`（一句话对两种来源都说得准：当前来源无法安全转 SVG，请改用 PDF），
      不把静态来源错标成「脚本里的自定义函数」。
    * `unpaired` 里的图只是这次没取到配对（会话已淘汰），不是图本身画不了：有别的图缺口时只按别的图报原因；
      缺口全是它们才报 `svg_snapshot_missing`（先运行脚本）。
    都带图名，不让 `imported_page: A static PDF requires …` 这种内部串到界面上。
    """
    if not gaps or any(g.get("operation") != "imported_page" for g in gaps):
        return None
    by_id = {getattr(n, "object_id", ""): n for n, _ in ir.walk(rp.page)}
    figures: list[str] = []
    origins: set[str] = set()
    waiting: list[str] = []
    for g in gaps:
        node = by_id.get(g.get("object_id", ""))
        res = rp.page.resources.get(getattr(node, "resource", ""))
        if not isinstance(res, ir.FileResource):
            return None
        if res.source_id in unpaired:
            if res.source_id not in waiting:
                waiting.append(res.source_id)
            continue
        if res.source_id not in figures:
            figures.append(res.source_id)
        origins.add(res.origin)
    if not figures:
        return "svg_snapshot_missing", {"id": "、".join(waiting)}
    if origins != {"execution"}:
        return "svg_source_unsupported", {"id": "、".join(figures)}
    reason = ""
    for fig in figures:
        prefix = f"{fig}: SVG unavailable: "
        reason = next((w[len(prefix) :] for w in warnings if w.startswith(prefix)), reason)
    return "svg_figure_unavailable", {"figure": "、".join(figures), "reason": reason[:200]}


def _gap_text(gaps: list[dict]) -> str:
    return "; ".join(
        f"{g['object_id'] + ': ' if g.get('object_id') else ''}{g['operation']}: {g['reason']}"
        for g in gaps
    )


def _renderer_version(host: RenderHost) -> str | None:
    """child 自报的 PDFium 版本（render 身份的一维）；问不到就是 None——不知道就写 None，不猜。"""
    try:
        version = host.ping().get("pdfium")
    except Exception:  # noqa: BLE001 —— 身份里少一维，不是导出失败
        return None
    return str(version) if version else None


def _shared_host() -> RenderHost:
    from .renderhost import shared

    return shared()
