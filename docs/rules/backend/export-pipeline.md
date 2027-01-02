# 导出（ADR 0031 / 0046）

> 原文出自 `src/tavotto/AGENTS.md`「布局层（R18）」（2026-09-17 指导文档治理时按主题拆出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_export_pipeline.py`、`test_export_route.py`、`test_worker_export_pixel_budget.py`、`test_export_request.py`、`test_export_endpoint.py`、`test_tiffwrite.py`、`test_epsfile.py`、`tests/golden/filename_vectors.json`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 210
改到: `/api/export*`、`engine/exportreq.py`、`exportjob.py`、`exportroute.py`、`svgstore.py`、`svgexecution.py`、`tiffwrite.py`、`_serialize_figure`
主题: 导出（ADR 0031 / 0046） → `export-pipeline.md`
必守要点: 五端点一服务；文件名严格同源
-->

- **计算图表与静态 SVG 的统一导出**：原图和画布都消费请求里的图表模型、来源引用、有序编辑与渲染 profile。
  `_export_chart_snapshot` 按完整来源与计算身份冻结一次，`_export_chart_canonical` 复用同一配对；`native-manifest/2`
  的页面尺寸来自完整显示框 F。提交前仍核来源未被替换。静态 SVG 先冻结原始字节，经既有 SVGIR/PDFWriter 转换，
  PDF、PNG、TIFF 共用该 Canonical PDF；SVG 保留同一来源，EPS 沿用字节绑定的活 Figure 资格。
  磁盘 PDF 与位图也先暂存再逐格式消费。合并 PDF 的作业内缓存包含完整 OriginalSource（含私有历史引用），
  不能用不含私有引用的公开 plan identity 代替它。看护 `test_chart_export_pipeline.py`、`test_chart_native_export.py`、
  `test_static_svg_original.py`、`test_raster_svg_original.py`、`test_export_svg.py`。
  SVG 配对与仅为 EPS 查找现成 Figure 时才限制已有执行；既有 PDF/位图的编辑与 runtime 来源仍走原惰性重建及来源确认链。
  看护 `test_rendercore_app.py`、`test_foundation_script_first_run.py`、`test_selected_artifact_api.py`。
  SVG 取不到现成会话与归档、而同一作业还要 PDF / PNG / TIFF 时（`_execution_source_for_formats`，原图与画布共用）：
  起一次性 worker（`_replay_session`，不进池、不登记执行，别的面板保存的版本不失效）画一次配对，各格式从这一版出；
  native / R、没画成、或同时要 EPS 时照「不要 SVG」的路出，只让 SVG 一项报 `svg_snapshot_missing`。
  指定了保存快照 / 历史出处的照旧整份失败，只要 SVG 时不启动脚本。源码样式事务待恢复时，磁盘面板与 runtime 素材一样拒绝执行（`_refuse_pending_style`）。看护 `test_export_svg.py`。
- **计算原图 EPS**：`rendercore/originaleps.py` 复用 SVGIR 与既有字形/路径 PS 写入器准备完整场景，
  既有 chart worker 的固定 `pack_eps` 动作封装 EPS；不扩展 pdfbackend 公共合同，不新增 PDF→SVG 转换。
  透明度、图片或超过展开预算等不可表达情况只让 EPS 失败；其余格式保留成功结果。
  看护 `test_native_scene_eps.py`、`test_chart_eps_export.py`（独立 Ghostscript 不在时像素比对明确跳过）。

- **修改后的 .py（ADR 0171）**：`include_edited_script` → `ExportRequest.include_script`，产物是 `outputs[]` 里 `format: "script"` 的一项（`exportjob.SCRIPT_KEY`，不进 `FORMATS`），名字 `<基名>_edited.py`。**原脚本一字节不动，不写项目目录**。`app._produce_edited_script`：`engine/scriptadjust.build` 生成 → `_verify_edited_script` 用写回同一把尺重放（影子脚本 + 隔离模式）→ 不一致或像素没比成都报 `script_export_diverged`、不交付，图片格式照常；热态已报过的同一条警告（元素已不在脚本里）不算分歧，列进 `skipped`；目标与原脚本是同一个文件报 `script_export_same_file`。只对单张图；`WRITES` / `NOT_WRITABLE` 必须覆盖 `overrides.HANDLERS` 全部键；`WRITES` 的每个键要么在夹具图上真写进脚本并过验证、要么在 `_DEDICATED` 点名专用用例（`test_every_writable_key_is_swept_or_named`，2026-11-16），导出脚本要的夹具图只追加在 `tests/support/scriptadjust_figures.py`。看护 `tests/test_script_adjust*.py`。
- **计算 SVG（ADR 0182）**：原图及画布按模型、绑定、编辑列表和来源引用取计算快照。画布内相同来源的实例各取自己的编辑。
  原图物理尺寸取快照显示框，原图 SVG 携带复算所需的 ChartBundle。PDF 和位图用同一份 RenderCore 转译结果。
  同步和后台导出在发布前复核本次使用的来源摘要；变更时返回 `chart_source_changed`。预检将这类来源标为 `declarative`，
  EPS 与修改后的 Python 脚本逐项报告不可用。看护 `tests/test_chart_native_api.py`。
  **图自带的样式随文件走**：`original.source_overrides`（面板记着的来源样式，目前只有 Origin 导入会记）写进可编辑 SVG 根下的惰性
  `<metadata id="tavotto-source-styles">`（绑原场景摘要），导入与 `/api/svg/chart/inspect` 读回，只用来区分「用户改过的」与
  「图本来的样子」。不属于包载荷：包是闭集字段，加字段旧版打不开；`<metadata>` 不进可见图摘要，旧版照常打开、画面不变。
  缺省不写；格式不对或摘要对不上整段当作没有，点名图里没有的对象只丢那几项，不猜。看护 `tests/test_chart_source_styles.py`。
- **导出（ADR 0031，2026-08-31 定版）**：`POST /api/export`（同步）/
  `/api/export/start`（后台作业，进度经 SSE `export.progress`）/ `/state` /
  `/cancel` / `/validate` —— **五个端点、一个服务**。投稿核对的 `POST /api/pro/submission-check/export/start`（ADR 0216 §八.5）不是第六个服务：判权益后调同一个 `_start_export_job(spec, out_dir)`，只把目标目录换成用户选的投稿文件夹，进度照旧走 `/state`。「要什么」只有
  `engine/exportreq.py` 的 `ExportRequest`（缺省值一处），「怎么落盘」只有
  `engine/exportjob.py`（临时目录 → 全部产出完成 → `atomicio.publish_file()`
  逐个原子 replace）。
  * `scope=canvas` 合成页；`scope=original` 走 `pdfbackend.original_pdf/png`
    （矢量整页搬运不重画，位图**保源像素网格**）。`original` 段里**没有**
    x/y/w/h 与页面尺寸——想让画布缩放漏进原图导出得先改结构。
  * **画布 PDF 书签**由 `pdf_panel_bookmarks` 控制（画布 + PDF 且非旧契约缺省 `true`，显式 `false` 才关；界面恒为开，没有开关，ADR 0226 修订）。RenderCore 在写入面板后用同一份落位结果与页框
    的交集生成 PDF `FitR` 目的地。跳过隐藏、全透明及页外面板。按面板绘制顺序编号，使用用户给图面板取的
    名称。书签只改变 PDF 导航元数据，画面与其它格式保持原样。看护 `tests/test_export_endpoint.py`
    与 `web/e2e/chart-document.spec.ts`。
  * **画布 PDF 标注图层**由 `pdf_annotation_layer` 控制（缺省规则同上），只用于画布 PDF。编译期记录已编译标注对象
    的绘制序号。PDF 写入器就地标记对应的绘制指令，共用一个默认显示的可选内容组（OCG），保持标注和图面板
    的相对次序。阅读器关闭该层时只隐藏画布标注。同步导出 PNG / TIFF 仍使用默认显示状态的同一份 PDF。
    看护 `tests/test_export_endpoint.py` 与 `web/e2e/chart-document.spec.ts`。
  * **画布 PDF 图面板图层**由 `pdf_panel_layers` 独立控制（缺省规则同上）。编译期按面板实例位置记录名称。隐藏、
    全透明、目标框与页面无交集的面板跳过。PDF 写入器把每张面板的绘制指令就地放入独立可选内容组
    （ISO 32000-1 §8.11），包括其裁剪与变换。图层按绘制顺序编号，默认显示。合成顺序和同步位图产物保持一致。
    看护 `tests/test_export_endpoint.py` 与 `web/e2e/chart-document.spec.ts`。
  * **画布 PDF 文字附件**由 `pdf_text_attachment` 控制（缺省规则同上），只用于画布 PDF。编译后的画布文字对象
    按绘制顺序携带原文，包含公式标注的输入文字；隐藏、空白、图面板内文字与项目元数据不进入附件。
    无文字时显式请求生成空列表。标准 PDF 附件名为 `tavotto-canvas-text.json`，MIME 为
    `application/json`。v1 JSON 记录 `schema_version`、`source=tavotto.canvas.text`、
    `page=1`、`annotations=[{"text":…}]` 和 `page_fingerprint`。
    `rendercore.pdfsemantic.read_canvas_text()` 按指纹记录的 qpdf 版本复算。算法
    `qpdf-page-sha256-v1` 把唯一一页复制到新 PDF，按确定性 ID、禁用对象流、解码通用过滤器并关闭压缩的设置写出，再算
    SHA-256。核对范围为页面、其内容流及资源，目录级的书签、附件和图层开关默认值在范围之外。更换 qpdf 版本时
    读取器报告指纹格式不受支持。PDF 编辑器重编码专用图像流或重写页面对象也可能使旧指纹失效。导出器在发布前用同一读取器
    重开产物并核对计划中的文字。看护 `tests/test_export_endpoint.py` 与 `web/e2e/chart-document.spec.ts`。
  * **透明背景（QA 1207 P1-5）**：`background=transparent` 且有 PNG / TIFF 且有带可运行脚本的图时，作业分两遍（`_export_produce_transparent_pass`）：矢量格式与修改后的 .py 走原路，
    位图格式在 `_transparent_figure_pass` 里让 worker 序列化带透明 figure / axes 底色的中间 PDF（有脚本的面板零编辑也现画）。PDF / SVG / EPS 与不透明路径的产物不变（用例比对 PDF 里的白色填充数）；零编辑的磁盘位图不在内（采用闸，ADR 0139）；这是对「一次作业里同一张图的所有格式出自同一个基准」的**明确例外**（经用户勾选才发生、同一活 Figure 再序列化一份，ADR 0139 修订 2026-12-08）；
    两遍共用一次冻结的磁盘原件。保留原件的 PDF 只有在同一次脚本执行也能复现未裁剪的原件（含原有底色和透明度）时，才采用那一版去底色的输出。
    没有脚本的图只去页面底。现画不成、执行中途变更或原件核对失败时保留原件、只去页面底，提示 `transparent figure background unavailable`。
    已编辑和用户明确要求重画的实例仍按其选择导出。worker 侧字段见 `worker-protocol-and-lifecycle.md`。
    看护 `tests/test_export_transparent_figure.py`。
  * **PPI 只在有位图格式时是数字**，否则 `None`；`partial` 是独立一档
    （成功的照常交付，失败的带自己的 `error.code`）；覆盖策略闭集
    `ask`/`replace`/`rename`，`ask` 撞名时**不渲染不写盘**。
  * 后台作业必须 `app.bound_project(ctx)`：`_request_ctx()` 的兜底是默认项目，
    多项目并存时不绑定 = 成功地导出了另一个图库的同名图。
  * **作业的终局字段先于终局 `status` 可见**（issue #381，2026-09-16）：
    `/api/export/state` 在另一线程读 `to_payload()`，看到的是一份快照；写者的
    顺序固定为 `finished_at` / `phase` / `error_*` → `status` → `_emit()`，三条
    终局路径（`run()` 的 finally、`_fail()`、conflict 分支）一个不例外。反过来写
    的话读者会拿到 `done` + `elapsed_ms: None`——Windows 上删临时目录慢到 20ms
    的轮询都踩得中。判据的主语是**读者看到的快照**，不是写者的顺序；看护用例
    `test_a_terminal_status_is_never_visible_before_its_timing` 把窗口撑开量它。
  * **作业记得是哪个项目发起的**（T04）：`ExportJob.project_id`（私有，不进 `to_payload()`）。`/api/export/state` 与
    `/cancel` 对别的项目的 job_id 读作 `unknown` / 不可取消；终局时 `_emit` 冻结一份白名单诊断快照（见 `diagnostics.md`
    「任务绑定诊断」）。**不读 `to_payload()`**：完整请求（含文件名、导出目录）留在既有私有执行层。
  * **旧契约一个字节不变**：没有 `filename` 的请求（`stem`/`dpi`，或
    `items[]`+`texts[]`）抬成同一个作业，文件名照旧带时间戳，回执照旧有
    `files[]`/`export_dir`/`warnings`，报告照旧叫 `_proof.json`。
    新路径的报告叫 `<基名>_style-check.json`（v3，`kind` 不变）。
    报告里「交付了什么」只认真正落盘的文件（`app._style_check_delivery`）：`formats` = 实际交付的格式、`failed_formats` = 请求了没交付的；
    `background` = 实际生效的背景（`white` / `figure_transparent` 位图「透明那一遍」里有脚本的图由脚本连 figure / axes 底色一起去掉〔worker 回了 `transparent: True`；没去掉的图另有警告〕 / `page_transparent` 只去掉页面底、图里脚本自己画的底色保留 / `as_source` 文件沿用来源底色），
    `background_requested` 才是请求值。**`background` 由各生产路径通过 `Produced.background` → `Output.background` 如实声明，不许按请求 + 格式推断**
    （位图源逐字节复制 = `as_source`；矢量源栅格化与走 RenderCore 合成的路径〔画布、带留白 / 标注的原图〕= `page_transparent`；没声明 = `as_source`，如 EPS、合并 PDF、原样复制的 PDF / SVG）；
    `files[]` 每项带自己的 `background`。新增会处理透明的生产路径必须同时声明它。前端不读这份报告。
  * 文件名规则是**严格同源对**（`web/src/lib/exportName.ts`），
    `tests/golden/filename_vectors.json` 两侧各跑一遍；**首尾空白的字符集
    写死一份**，不许退回 `str.strip()`/`String.trim()`（两者认的集合不同）。
  * **EPS 与 TIFF（ADR 0046，2026-09-06）**：格式顺序最初为 `(pdf, png, eps, tiff)`，
    新格式追加在后。TIFF 与 PNG 出自**同一次栅格化**（`Canvas.save_tiff` /
    `pdfbackend.original_tiff`），编码器是纯标准库的 `tavotto/tiffwrite.py`
    （Deflate 无损；父进程没有 Pillow，**别为它引进 Pillow**；条带经 `tavotto/deflate.py` 并行压、产物逐字节同串行，ADR 0077）；位图源的分辨率
    标签只写源文件自己声明过的密度。原样导出位图时，`_declared_density` 从冻结源读取 `originalspec.raster_dpi` 摆正后的横纵密度。
    PNG 原件仍逐字节复制。检查器用成品自身的 eXIf 把 IHDR 尺寸和 pHYs 密度一起换到显示轴。
    转码 PNG / TIFF 及检查计划共用这两个数，缺失时保持未知，不能把解码器补出的 72 dpi 或矢量栅格化的 ppi 当作照片声明。
    EPS **只有 worker 的 matplotlib 写得出**
    （计算原图的场景准备见上文）：`scope=canvas` 逐项报 `eps_not_for_canvas`，
    没有脚本的图报 `eps_needs_script`（有脚本但没有活 Figure 另报 `eps_needs_live_figure`），其余格式照常交付；已有活 Figure 时，EPS 与 PDF/PNG/TIFF
    按同一冻结回执序列化；没有那一次执行的活 Figure 时按下文「EPS 重放」处理，磁盘来源的格式不受影响。**不许**用 `Pixmap.save(…, "ps")` 之类把位图裹成 PS 冒充矢量。
    **选中的磁盘位图和 PDF** 以冻结的原件为准。勾选 EPS 不替用户采用脚本，不改变 PNG / PDF / TIFF / SVG。
    `_disk_eps_execution_id` 在冻结文件前锁定已有的活 Figure，冷会话不接纳稍后才出现的运行（只认下文重放并核对过的那一次）。
    `_verify_disk_figure` 按原件密度画出未裁剪的候选位图（JPEG 先按 JPEG 编码），
    两边都保留原像素网格。PDF 沿用原始保存策略（`snapshot_only`），避免强制嵌入 Type 42 字体改变对照。
    `artifactcontext.validate_candidate` 核对图幅与像素，再绑定同一执行回执序列化矢量 EPS。
    核对失败或中途重跑只让 EPS 报 `eps_source_unverified`。带裁剪 / 蒙版 / 标注也按这一顺序。
    **原图导出带画布标注（QA-WIN-20，2026-10-31）**：`original.objects`（`OriginalSource.objects`，仅 text / arrow / shape / path / pathText，坐标已由前端换算到导出页面、
    图幅外由页面裁掉；非空时 `w_mm` / `h_mm` 必填，否则 `bad_objects`）。非空时 `app._export_produce_original_annotated` 构造「页面 = 面板框 + 留白，面板在左、上留白处，标注按层叠顺序摆放」的
    画布请求交给 `_export_produce_rendercore`——标注绘制只有 RenderCore 一份。PDF / SVG / PNG / TIFF 直接出自这份合成（SVG 能力与整版一致：同一个源整版给不出 SVG 时这里给同一个稳定码）；
    位图由 `raster.original_grid` 按各轴的源像素数与图幅反推密度。等密度时优先取长边减小图幅读数取整误差。按裁后图幅与留白确定两轴的原图网格，
    整页与分带均直接按这个网格渲染。**EPS**（自写叠加，ADR 0046 补记；**不用 Ghostscript / 任何外部程序**）：
    worker 的 matplotlib 照旧出原图 EPS，`engine/epsoverlay.compose` 把它按 EPSF 嵌入惯例（保存状态 + `/showpage {} def` + `%%BeginDocument`…`%%EndDocument` 原样嵌入 + 恢复）
    放进外层 EPS（BoundingBox = 图幅），再叠 `rendercore/epswriter.overlay_ps` 把 `plan.compile_page` 为同一组标注编出的 IR 写成的 PostScript 运算符（路径 / 填充 / 描边 / 线型 / 裁剪 / 变换；
    文字是批准字体的字形轮廓路径）。PostScript 没有透明：标注含 alpha<1、透明组、位图、外来页时这一项逐项失败 `eps_annotations_unsupported`（params `operation`），
    其余格式照常交付，**不静默丢标注**；用户在导出前选了「EPS 按不透明导出」时请求带 `eps_opaque: true`（`ExportRequest.eps_opaque`，只认严格的 `true`、只对 `scope=original`、缺省不进请求 / 计划身份 / 产物，逐字节不变），`_produce_annotated_eps` 在写 EPS 前用 `epswriter.flatten_alpha` 把这一页 IR 的常量 alpha 与组不透明度压成 1（只压 EPS 这一份，其它格式用的页面不动；位图 / 外来页仍拒绝）；原图 EPS 本身给不出（没有脚本等）沿用 `eps_needs_script` 等原码。没有标注（缺键 / 空）时走旧分支，请求语义与输出逐字节不变。
    **单一来源 / 图层次序 / 横纵密度**（#1551 评审）：标注与未加标注的原图共享上面的来源判定。
    `original.objects_below` = `objects` 里前几个画在图下面（z 序保留，EPS 里写在嵌入段之前）。位图源横纵密度不同（逻辑 mm 宽高比 ≠ 像素宽高比）时，
    文字、行距、描边和照片统一按逻辑图幅合成，PNG / TIFF 按两轴密度一次栅格化，避免把照片拉伸后再缩小。pHYs / TIFF 分辨率写源的 x / y 密度（`RasterBuffer.dpi_y`），成品检查分别核对两轴。PDF / SVG 仍按逻辑 mm。
    看护 `tests/test_export_original_annotations.py`、`tests/test_export_original_look.py`、`tests/test_rendercore_inspector.py`。
    **单图留白 `original.pad_mm`**（ADR 0161 §3）：`[l, t, r, b]` mm，可为负，缺席或全 0 = 解析为 `()`，请求 / 计划身份 / 输出与从前逐字节相同。非零时
    （没有标注也）走 `_export_produce_original_annotated`：页面 = `box_w + l + r` × `box_h + t + b`（`OriginalSource.page_mm`），面板落在 `(l, t)`，`objects` 坐标以**页面**左上为原点；
    位图源的有效 ppi 仍按**图幅**（源像素网格与图幅一一对应），横纵密度不同时 `raster_target` 取整个页面的像素数；EPS 经 `epsoverlay.compose(offset_pt=…, clip_page=True)` 把原图 EPS 嵌在 `(l, b)`、整页裁到 BoundingBox。
    非零时 `w_mm` / `h_mm` 必填；四元组不合法或页面 ≤ 0 → `bad_pad`（碰磁盘之前拒绝，`web/src/i18n` errors 中英两份）。看护 `tests/test_export_original_pad.py`。
    **画布上的呈现 `original.crop / rotation / flip_h / flip_v / opacity`**（ADR 0028 §6，2026-12-13，所见即所得）：只带非缺省的，全缺省 = 请求 / 身份 / 输出与从前逐字节相同。
    任一存在时走同一条 `_export_produce_original_annotated`：面板节点原样带这五个字段（`plan._panel_node` → `placement.place`，几何唯一出处），
    面板框 = `OriginalSource.box_mm`（图幅 × 裁剪，90°/270° 对调；前端同源 `originalExportBox`），页面 = 框 + 留白；位图横纵密度不同且转 90° 时 `raster_target` 的两轴密度对调；
    EPS 经 `epsoverlay.compose(placement=(matrix, clip))` 用同一个 placement 矩阵嵌原图；`opacity < 1` 的 EPS 不带 `eps_opaque` 时逐项失败 `eps_annotations_unsupported`（`group_opacity`）。
    PDF 图像变换、裁剪路径与页面框保留十位小数。与页面轴平行的图像和裁剪框各为 PDFium 的向外取整留出至多 1/64 源像素的舍入余量。
    原图位图带正负留白时，按源像素间距采样整页，面板原点对齐像素边界，标注与面板一起移动。页面取整不拉伸照片。
    合并 PDF 的计划身份逐页包含 `clip`，变化一页的蒙版也会改变计划。
    单图合成（`original_page`）用无额外底色的场景生成 PDF 与 SVG。PNG / TIFF 栅格化时应用请求的背景，
    整页、分带和渲染身份共用这个值。防止单图裁剪、翻转后透明处被临时页面的白底填满。整版按页面设置铺底。
    不合法 → `bad_look`（crop 判据即 `ir._crop`）。判别看护 `tests/test_export_original_look.py`（分别比对已知源像素与等尺寸整版导出）。
    「谁来渲染」在导出路上的唯一调用点是 `_serialize_figure()`。
  * **SVG（X03，2026-10-15）**：追加为 `FORMATS = (pdf, png, eps, tiff, svg)`，前后端请求闭集同步；
    `original` 与 `canvas` 都走既有作业，不另开发布通道。SVG 是矢量格式，PPI 规则不变，文字**默认保留为 `<text>`**（ADR 0144，取代 X03 起的「一律转轮廓」；
    请求带 `svg_outline_text: true`（导出开关「SVG 文字转为轮廓」，只认严格 true、只在有 SVG 时生效、进计划身份）时一律交轮廓：RenderCore 用 outlines 策略、不读文字版，原图单格式不要文字版、配对交 path 基准；用户原生 SVG 文件里的 `<text>` 原样保留（ADR 0144 修订 2026-12-21）。`scope=original` 的 matplotlib 图走 worker 独立的 `svg.fonttype=none` 一路：export 的 `svg_fonttype` / `svg_text_path` 两个可选字段，
    path 基准字节与等价证人不动）；
    画布写入与有限产物验证见 `rendercore.md`，不承诺已通过真实 Office 验证。
    Figure 的 PDF/SVG 必须在一个 owner-thread 命令里、一次 overrides 应用下生成，沿用同一页面框、
    执行回执与 generation；**PDF 与 SVG（path 基准 + 保留文字）出自同一次 `Figure.draw`**（ADR 0150，`engine/teedraw`：
    `print_pdf` 里的 `MixedModeRenderer` 换成 `TeeRenderer`，版面度量取自 PDF），**单次绘制资格是白名单**（`_svg_pair_artist_blocker`）：图里每个 artist 的类与实例两层、所有可调用属性都必须是 matplotlib / mpl_toolkits 自己定义的
    （按代码出处认，不看 `__module__`；只读、不调用用户代码），否则阻断——能看到 renderer / 会被每个目标各跑一次 / 两遍之间会不同的代码（`draw_event`、自定义子类、
    `get_window_extent` 等实例覆盖、`agg_filter`、axes locator、注解坐标回调、path effect……）靠这一条整体覆盖，不再逐个列黑名单。transform / scale（用户 Transform 子类、FuncScale / FuncTransform 的用户函数：renderer 拿对象自己求值）两种口径都核；
    唯一例外是封闭的值槽 = Axis 的 formatter 与 locator（它们在 Axis.draw 阶段只算一次，计数器 FuncFormatter 照常放行）；另保留 `_svg_pair_env_blocker`（自定义 `Figure.savefig` / canvas / 打印方法 / 注册后端）。`teedraw.status()` 自检先于任何导出，
    不过就退回「二次绘制 + 完整回调阻断」并把自检结论带进原因。响应里 `svg_pairing` = `single_draw` | `two_pass`。
    `teedraw` 的替身只对「当前线程会话 + 会话那张 figure」生效，别的线程 / 别的 figure 的 `savefig` 原样。
    **#1185 SVG 素材字节绑定的等价证人不走 tee**（独立 savefig，见 ADR 0150「为什么不走 tee」），且**有任何用户回调就不绑**（响应 `svg_strict_blocker`）。
    **自动捕获和导出要求 `require_built`**：只用已经运行并接纳的 Figure 或已验证的冻结对，冷 worker /
    过期会话 / 缺失表示不能触发脚本重跑；自动捕获遇到被保留的阻断在 draw 之前拒绝。**未知当前回执不是旧配对的许可**：磁盘 current marker
    与预览 metadata 不能补造当前执行证据；没有文档引用时，执行源必须有当前进程实际观察到的回执。
    文档面板的 `figureSnapshot` 经请求字段 `figure_snapshot` 传入，闭集结构与存储合同见
    `layout-versions-and-documents.md`。冷态且当前回执未知时，明确引用可导出保存时的版本；
    **仅导 PDF 也必须按该引用取同一版本**，不能换成当前文件或另一次执行。已知新回执与引用不符时拒绝旧引用，
    即使新一代捕获 / 持久化失败也不回退。旧无 owner 引用只可由注册表或缓存描述符正向重算
    精确 runtime ID 的归属证据否决，不能借缓存授当前资格或猜静态来源。实际执行边界按 script + run_config 撤旧输出全集，不依赖新描述符非空；
    执行中、零图、异常、部分捕获与开始后取消都不能借旧配对。safe 回执实例含真实 execution ID，workerd 透明重开也分代；
    隔离写回 verify/one_shot 不替代当前执行。native 只用可信 target-start / 成功 release 的事实，不把 hello 当执行。
    引用无效或对应资产缺失同样报错，不静默换来源；只读快照查询同步核在途执行事实。
    无 override 的静态 PDF 可由独立接纳且绑定到**当前精确字节 hash** 的配对授权，不依赖未知的运行回执；
    同名邻居文件、预览、任意旧导出不算，已知新回执仍须匹配。
    opaque PDF 的 SVG 逐格式失败并指出来源，其他成功格式照常交付，不整页转位图或少画面板。
    面板缺同 Figure 的 SVG 表示时，该项失败带**面向用户的码**（`rendercore/job._svg_panel_gap`）：脚本现画的图 `svg_figure_unavailable`
    （`figure` 图名；`reason` = worker 给的配对阻断原因，如自定义刻度函数；`detail` = 内部原文，只进诊断），静态 PDF / 位图 `svg_source_unsupported`；
    不得再让 `imported_page: A static PDF requires …` 这类内部串落到界面。
    首次明确运行后自动尽力捕获全质量对，捕获失败不把成功运行或正常 PDF 导出变成失败；
    保存布局先冻结精确编辑变体再一次原子写正文，失败清除待保存正文的旧引用并返回来源 warning，布局仍可保存。
    持久化与旧项目恢复边界见 `layout-versions-and-documents.md`。
    看护：`tests/test_export_svg.py`、`tests/test_svg_execution_lifecycle.py`、`tests/test_worker_svg_pair.py`、`tests/test_svgstore.py`。
    画面存档只收轮廓版；保存 / 导出的同一次绘制另把文字版旁存到兄弟目录 `figure_snapshot_text/`（`engine/svgtextstore`，按轮廓版 sha256 认，不进存档记录与项目包），
    没有活 Figure 的带引用导出取它，不为此跑脚本（ADR 0144 修订 2026-12-27；看护 `tests/test_export_svg.py` 的 reopened / kept_text 用例）。
  * **一次作业里，同一张图的所有格式出自同一个基准（#1185 / #1209，A3）**：做不到的格式逐项失败并给出
    真实原因，**不得悄悄换来源、不得为某个格式重新执行脚本换来源**。SVG 素材（`scope=original`、无编辑）的
    基准是**文件字节**（sha256 取磁盘原始字节）：svg = 这份字节；eps 只有「Figure 被证明出自这份字节」（`_svg_asset_binding`，
    与 PDF 路径同一个 `svgstore.load(…static_sha256=…)` 先例）才给；没有绑定就绝不启动 worker。
    断言写在**作业汇总处**而不是各格式路径里：`Produced.basis`（`copy`/`convert`/`redraw` + 基准 sha256）由生产路径
    如实声明，`exportjob.enforce_one_basis` 对结果核一遍，基准身份与参照不同（含无证明的 `None`）的那一项改成
    `export_basis_mismatch`，其余照常交付；没声明 `basis` 的路径尚不受约束（#1209 A2 把其余路径接进来）。
    失败原因三档、互不混用：`eps_needs_script`（注册表里确实没有脚本）/ `eps_source_unverified`（有脚本，
    但没有字节绑定的证明，或重放出来的不是同一幅画）/ `eps_needs_live_figure`
    （有脚本、没有活 Figure，且没有可对照的依据或重放起不来）。前端 `epsAvailability` 拿不到绑定事实，不预先禁用，
    由后端逐项失败并显示真实原因。看护：`tests/test_export_svg.py`
    （`never_come_from_two_bases` / `byte_bound` / `asserts_one_basis` / `cold_worker_eps` / `saved_by_the_live` / `differs_from_the_live`）。
    **绑定的写入**（`_bind_svg_asset`，在 `_capture_svg_snapshot_best_effort` 里，与 PDF 的 `static_sha256` 同一机制、同一个 `svgstore`）：
    脚本运行后，项目根下 `<stem>.svg` 与活 Figure 刚导出的候选 SVG 抹平 matplotlib 每次都变的日期 / 随机 id 后
    摘要相同（`svgcheck.canonical_digest`）才写；文件名只提名候选、不构成证明；不同就不写。
  * **EPS 重放（`app._replay_original_eps`）**：EPS 只能由 matplotlib 现写。要的那一次执行没有活 Figure（重启后没进图、
    常驻会话被挤掉、之后又重跑过）时，只要手里有能对照的依据，就用一次性 worker（`pool.one_shot`，safe 档）跑一遍脚本、
    套上请求里的修改，核对是同一幅画才出 EPS：保存版本（`figure_snapshot`）走 `_verify_replayed_figure_pair`，磁盘原件走
    `_verify_disk_figure`，SVG 素材比归档 SVG 抹平日期 / id 后的摘要。写进 EPS 的是另一次绘制，所以图里有任何用户回调（含只算值的刻度
    formatter / locator：worker 回 `svg_strict_blocker`，matplotlib 自带的不算）一律拒，不靠核对那次画得一样。配对回应没有明确确认（`svg` 路径、无 `svg_error`、有
    `svg_pairing`、SVG 文件在）同样不出，按起不来处理。
    不同或被拒 → `eps_source_unverified`；起不来 →
    原来的 `eps_needs_live_figure`；只影响 EPS。native / R 图绝不替用户执行（runtime 素材与磁盘原件同过 `_replay_may_run`；磁盘原件看同一张图的物化描述符档位）。一次性 worker 不进池、不登记执行账本
    （不挤掉开着的图，不让别的面板的保存版本失效），全局同一时刻最多一个（与 SVG 配对共用 `_replay_session`），作业取消时硬杀（结束前持续补杀）。
    同一作业里 `pool.execution_identity` 相同就复用那一个（脚本、import 到的项目内模块、数据变了另起，跑不成的不重跑；
    起会话新增维度要同步进 `execution_identity`）。**看不全就不复用**（`_dependencies` 回 None）：worker 经审计钩子报
    读过 / 列过的全部路径（`InputObserver.replay_inputs`，项目外的记状态 + 摘要），起子进程、连网络、载入 C 层读文件的库、
    清单截断一律算看不全。仍看不到：清单外的自写 C 扩展直接 `fopen`、只探存在性而不打开的动态路径、时间与随机数。
    作业结束后闲置留在池里（`pool.park_one_shot`，最多一个、不持锁、`ONESHOT_LINGER` 30 秒），下一个同键的作业接手
    （界面「单独导出」一张图一个作业）；取用前照样核依赖与环境代。换键、到期、内存紧、项目关闭 / 会话作废 /
    进程退出（`pool.close_parked`）即关；Windows 上工作目录在项目内的会话不留（`pool._pins_project_folder`：留着会让项目
    文件夹改不了名；判不出按在项目内）；取消或失败的作业不留。
    **途中换掉的活 Figure 不重放**：作业开头锁定了那一次执行（磁盘原件带 `expect_receipt_id`；SVG 素材在核绑定前
    活的就是绑定那次），之后被重跑顶掉或脚本登记消失 → 直接 `eps_source_unverified`，不另跑脚本。
    看护 `tests/test_export_svg.py` 的 `replayed` / `reopened` / `live_limit` / `native_figure` / `native_or_r` / `cancelling` 用例。
  * **来源成为值：`engine/exportroute.py`（#1209 / A2a）**：「这次导出这张图用哪份来源」只在这一个纯标准库模块里回答
    （不执行、不读文件、只收调用方给的事实）。`wants_execution()` 是 `_resolve_panel_source`、原图范围的
    `execution_source`、`rendercore.sources.needs_execution` 共用的唯一谓词。仅加选格式不能改变来源。
    `/api/export/validate` 在响应里带 `route`（`panels[id].source / embeds_disk_bitmap / formats[fmt] = {how: copy|convert|redraw|unavailable, reason?, conditions?}`），
    只回事实、不拦导出；`conditions`（`live_figure` / `disk_source_match` / `svg_asset_binding` / `figure_snapshot`）是 route 给不出、导出时才核的前提。
    route 算不出时响应不带 `route`（附加事实，validate 不因此失败）。原图范围里嵌入磁盘原件的 PDF / PNG / TIFF，
    产物 manifest 的 `provenance.sources` 记那份原件的 SourceArtifact（现画的临时 PDF 没有可独立核对的回执，不编）。
    与前端 `exportRoute.ts` 的 `embedsDiskBitmap` 同源对：`tests/golden/export_route_vectors.json`；看护 `tests/test_export_route.py`、
    `tests/test_export_route_vectors.py`。每个面板另有 `offers.eps`（不论勾没勾，EPS 给不给得出）。前端读 route 见 `docs/rules/frontend/export-pipeline.md`。
  * **有限产物验证（U08，ADR 0068）**：`exportjob.run(inspect=…)` 在 `produce` 之后、提交点之前重新打开
    每个封口的临时文件（接线层 `engine/artifactinspect.py`，两个入口共用；检查器 `rendercore/inspector.py`），拒绝的那一项 `artifact_rejected` 不发布（partial 语义不变），合格的
    带 `Output.manifest`（`inspector.summary()` 投影，旧字段一个不动）。请求可带 `inspection: {mode: standard|strict,
    profile_id}`（缺省 standard，老客户端等价）；strict 的阈值只从 `profilestore.resolve_spec` 来。细则在 `rendercore.md`。
    SVG 的 summary 另带 `text_outlined`（QA-WIN-08）：生产者在计划里报 `text_outlined: true`（没有 `<text>` 且有 matplotlib 的 `<g id="text_N">` 轮廓文字组，`artifactcheck.check_svg`）才为真，回执据此说「文字已转成路径」；没报就是 false。

## 多页 PDF：把同一份 PdfPages 的几张图合成一个文件（#1370 PR3）

- **请求**：`merge_pdf: {pages: [<original 段>, …]}`（`exportreq.MergePdf`）。`pages` 按页序给每一页的来源，形状与 `original` 完全相同
  （各带自己的 overrides / 快照引用 / 来源上下文）；页序由请求定、后端不改——前端按 `pdf_pages.page_stems` 的顺序传，同一张图写了多页就重复。
  `filename` 就是多页 PDF 的基名（默认取 PdfPages 的文件名），走**既有**命名规则，没有新规则，`exportName.ts` ↔ `filename_vectors.json` 不动。
  加字段不升协议版本。
- **只在 `scope=original` 且 `formats` 恰为 `["pdf"]` 时合法**；同时带 `original`、页数为 0 或超过 `MERGE_PAGES_MAX`、非 pdf 格式、canvas 范围一律 `bad_merge`
  （碰磁盘之前拒绝，文案两种语言）。SVG / PNG 没有「多页」，所以对话框的勾选只在 PDF 格式下出现，勾上后每张图的单页 PDF 不再单独出，其余格式照旧逐张导。
  页内的错误沿用 `original` 的码（`missing_figure` / `bad_overrides` …）。此时请求的 `original` 就是 `pages[0]`，所有只认单张图的消费者（route / 遥测）按首页读。
- **合并只有一个调用点**：`app._export_produce` 在 `merge_pdf` 非空时转到 `_export_produce_merged_pdf`。每一页先走**现有的单页 PDF 导出**
  （`_export_produce_original`，借 `_PageJob` 替身换成单页请求，`do_export` 与 #1355 的配对代码一字不动），再由 `pdfbackend.concat_pdf`（实现在 `rendercore/facade.py`，应用不直接碰原生 PDF 库）
  用 pikepdf `pages.extend` 按页序拼成一个文件，合成**一个** `Produced`；同一来源 + 同样编辑的页只导一次、按页序重复放（不做快照，只提示）。
- **任何一页失败 = 整个多页 PDF 失败**，带那一页自己的错误码，不交付缺页的文件。页数与页序写进回执 `request.merge_pdf = {page_count, figure_ids}`。
- **已知代价**：字体每页各嵌一份（每个单页文件自带子集字体，搬运不跨页去重），文件比脚本里 `PdfPages` 直接写出的偏大，内容不变。
  产物检查器按首页核页面尺寸；`vector` 取各页的与。
- MCP 的 `tavotto_export` 走 `bridge.export`（按会话里的图直出、没有 `original` 段），不接这个字段。
- 看护：`tests/test_export_multipage_pdf.py`（页数 / 页序 / 重复页 / 非法组合 / 失败不交付 / 单页不变）；前端 `lib/pdfPagesMerge.test.ts`、`ExportDialog.test.tsx`。

## 位图像素预算：两条路径各一份，互不替代

- **worker 直出位图**（`figsession.do_export` → `Figure.savefig`，写回事务的 600 dpi PNG 目标走这条）：
  Agg **整幅 RGBA 一次分配**。预算**没有写死的像素数**（2026-12-21 维护者：不能规定一亿像素上限，TVM-PVPD 的
  12934×8050 写回被它拒了）：`figcapture.export_raster_budget` = 本机物理内存总量的一半 ÷ 每像素峰值字节
  （实测 png / tiff ≈ 4 B/px，Agg 缓冲直接编码，1.04 亿像素峰值 0.46 GiB；jpeg 等经 Pillow 转换按 8 B/px；
  读不到总量按 8 GB 算），再与格式边长硬上限（WebP 16383、JPEG 65500，折成等效像素数）取小。用总量不用
  可用量：同一台电脑同一张图导不导得出不随此刻的内存占用变。格式闭集 `RASTER_EXPORT_FORMATS`
  （pdf / svg / eps 等矢量格式不检查）；`MAX_EXPORT_RASTER_PIXELS` 只是测试覆盖口（默认 None）。
  **判据的主语是 savefig 即将分配的每一块栅格**：最终栅格取 `bbox_inches` 生效后的真实尺寸
  （frame、脚本设的 `savefig.bbox="tight"` 都按 `print_figure` 同一做法量，tight 先在导出 dpi 下走一遍不出图的
  draw 再取 `get_tightbbox` + `pad_inches`，看护用例与 `savefig` 真写出的像素逐一相等）；名义画布（figsize×dpi）
  在有布局引擎或 tight 时也会被分配，同样核。检查在 `overrides.apply` 之后、`mkdir` / 任何写入之前
  （`figsession._check_export_raster_budget`），超了抛 `ExportRasterTooLarge` → 协议错误
  `export_raster_too_large`（extra：`width` / `height` / `max_pixels`，非 retryable）→ `pool.WorkerError`
  → `pool.recovery_params` → `app._worker_error_payload` 的 `params`；写回事务沿用既有 409 + `stage: "verify"`、原件零改动。
  **不降 dpi、不缩尺寸、不放行「差一点」**；预算没有对外调参入口（测试设 `MAX_EXPORT_RASTER_PIXELS`）。
- **RenderCore 最终导出**（`rendercore/renderchild.py` 的 `DEFAULT_MAX_PIXELS` / `DEFAULT_MAX_TOTAL_PIXELS`，
  条带栅格）：PDFium 按带渲染、整页不落内存，模型不同：`DEFAULT_MAX_PIXELS`（64 M）是整页 / 分带的**分界**、固定且与机器无关
  （带渲染与整页渲染不逐字节相同），`DEFAULT_MAX_TOTAL_PIXELS`（25 亿）只防失控的尺寸（A0 @ 1200 ppi = 2.23 G 放得下；
  条带内存与整页无关，实测 11 亿像素父进程 252 MiB）。**它不能证明 worker 直出安全，反之亦然**；
  改任一份预算不连带另一份。位图**源**（嵌进导出的照片）的解码预算另有一份，按本机内存算，见 `rendercore.md`。
- 看护：`tests/test_worker_export_pixel_budget.py`、`tests/test_write_back.py`（超预算 409 零改动）、
  `tests/test_error_codes.py`（文案两种语言）。
- **matplotlib 3.11.0 / 3.11.1 的 PDF 丢 hexbin 格子**（上游 #31999，3.11.2 已修）：那两版拿偏移量当标记中心
  判断「在画布外」，hexbin 的偏移量只是差值。`figsession._pdf_keeps_visible_cells` 只在这两版、只在导出 PDF 时
  把图形不含原点的集合改走通用画法；不改用户脚本自己的保存。看护 `tests/test_hexbin_pdf_export.py`。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 五个端点一个服务
- `original` 段没有 x/y/w/h
- `partial` 独立一档
- 终局字段先于 `status` 可见
- 文件名规则严格同源对
- EPS 只有 worker 写得出、不伪称矢量

- X03 原图仅 SVG：请求未带明确快照引用时，runtime / 有修改或显式已接纳的 Figure 可单次原生序列化，
  `require_built=True`，不需要 PDF 配对 guard。无修改静态文件仍须同源 hash 绑定；
  不把单份原生 SVG 写入配对存储，不启动或重建 worker。
- Figure 引用的约束同样覆盖 PDF-only 导出（见 `layout-versions-and-documents.md` 的引用一节）
- 导出取活 Figure 一律要求已有执行，不因勾选 EPS 或只选 PDF 启动冷 worker。无编辑磁盘源仍可交付；
  EPS 缺少活 Figure 单独失败，带编辑而无可兑现来源则拒绝，不退回未编辑原图。
