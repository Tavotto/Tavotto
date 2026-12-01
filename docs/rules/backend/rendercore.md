# RenderCore：Render IR、RenderPlan、字体政策、可检索文字、合成、栅格、facade 接线与有限产物验证（统一实施包 U06 / U07 / U08 / U10，ADR 0059 / 0060 / 0065 / 0066 / 0067 / 0068 / 0072 / 0077）

> 2026-09-20 随 U06 新增，2026-09-21 随 U07 加合成与栅格两节、随 U08 加 facade 接线与产物验证两节，2026-09-22 随 U10 切默认
> （RenderCore 是唯一渲染后端，PyMuPDF 退役）；速查行在 `src/tavotto/AGENTS.md`「按改动路径找细则」
> 表里（`rendercore/` 那一行）。这里是这一主题规则的**唯一全文**；速查表只留一行。
> 改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_rendercore_*.py` 及导出核验 / 身份 / 退役扫描等九份，全名单见细则末节
> `src/tavotto/AGENTS.md`「改到」压缩前原文（2026-10-23）：`rendercore/`（`ir` / `geometry` / `typography` / `fonts` / `sources` / `plan` / `placement` / `raster` 纯模型；`hbshaper` / `pdfwriter` / `svgwriter` / `rasterio` / `renderchild` / `renderhost` / `preview` / `job` / `facade` / `inspector` native 适配与入口；`identity` 四身份）、`fonts_allowlist.json`、`pdfbackend/canvas_coverage.json`、`scripts/fetch_fonts.py`、pyproject 的 `dependencies`（五个 native 包，U10 起）
> `src/tavotto/AGENTS.md`「主题」压缩前原文（2026-10-24，与正文同等有效）：RenderCore：Render IR、RenderPlan、字体政策、可检索文字、合成、栅格、facade 接线与有限产物验证（ADR 0059 / 0060 / 0065 / 0066 / 0067 / 0068 / 0070 / 0071 / 0072 / 0077） → `rendercore.md`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 330
改到: `rendercore/`、`fonts_allowlist.json`、`pdfbackend/canvas_coverage.json`、`scripts/fetch_fonts.py`、pyproject 的 native 依赖（模块分层见细则）
主题: RenderCore → `rendercore.md`
必守要点: 纯模型只许标准库、整包零 `import pymupdf`；`facade.py` 是契约的唯一实现；离开本机的只有 `inspector.public_projection()`
-->

- **分层是硬边界**（`tests/support/importgraph.py` 的 `rendercore_model` / `rendercore_native`
  两层 + 层规则，`tests/test_rendercore_model.py` 钉外部名字）：纯模型（`ir` / `geometry` /
  `typography` / `fonts` / `sources` / `plan` / `placement` / `raster` / `svgcheck` / `pathtext`）**只许标准库**与仓库里
  同样纯标准库的模块；候选包（pikepdf / fontTools / uharfbuzz / pypdfium2 / Pillow）只在 native 适配层
  （`hbshaper` / `pdfwriter` / `svgwriter` / `rasterio`）的函数 / 类里 import，PDFium **只在 `renderchild.child_main()` 里**（父进程
  import `renderchild` / `renderhost` / `preview` 不拉起任何候选包，`tests/test_rendercore_model.py` 钉着）；**整包零 `import pymupdf`**
  （U10 起整个应用闭包都是，`scripts/ci/retirement_scan.py` 看护），也没有边进 `pdfbackend` / worker 侧，反方向同样不许
  （契约层认识实现是反方向）。往纯模型里加一个第三方 import 的正确做法是把那段挪进适配层，不是给守卫开口子。
- **IR 就是 PDF 空间**：pt、左下原点、y 向上；矩阵行向量与 `cm` 同形；`Group` 先 `transform`
  再 `clip` 再 children；paint order = 列表顺序、hidden 不进 IR、**绝不按 id 排序**。画布毫米 /
  顶原点 → IR 的换算**只在 `plan.compile_page()`**，PDF 写入器原样落笔、不再翻 y；SVG 只在页外层适配
  输出载体的 y 向下坐标，不重新解释画布毫米或对象位置。测试里的几何期望
  **手算**，不调 `plan` 的换算函数反推（RC-095：写入 / 读取不同源）。
- **`ir.validate()` 是写入器的门**：NaN / Inf / 非正尺寸 / 不可逆矩阵 / 越界 alpha / 悬空资源 /
  不合闭集的 fill rule / cap / join，全部在进写入器之前以 `IRError(code)` 拒绝；`IR_ERROR_CODES`
  是闭集，加一条 code 同时补 `tests/test_rendercore_ir.py` 的负例（那里有一条用例要求每个 code 至少
  一条负例）。
- **Capabilities 是写入器的合同**（`ir.CAPABILITIES[格式][操作]`，三档 `native / rasterized /
  unsupported` + 理由）：声明 `unsupported` 的操作写入器必须以结构化错误拒绝，不静默降级、不整页
  位图冒充矢量；实现了新操作先改表再改写入器，`tests/test_rendercore_writer.py` 逐操作交叉核对两边。
  `plan.RenderPlan.unsupported` 在编译期就按格式列出这一页给不出的操作。
- **文字只有一条路**：`typography` 用同一份 shaped plan 量宽与落笔（RC-030）；分层只剩
  primary / cjk / missing——**没有 fallback 脸**，画不出的字进问题系统（`CompiledPage.problems`
  的 `glyph_missing`），不暗中回退系统脸；合成上下标（`⁵` → 上标 `5`）的用户原文随
  `GlyphRun.actual_text` 进 IR，PDF 写入器据此包 ActualText（RC-036）；SVG 按同一 shaped plan 写轮廓；字母式符号展开（`℃` → `°C`，`richtext.LETTERLIKE_EXPANSION`，ADR 0060 修订 2026-11-04）走同一条 ActualText 路、两档都生效，
  换行单元里用户原文侧补 `typography.ELIDED` 占位保持逐字符对齐（交给 `ShapedPiece.logical` 前 `user_text()` 去掉）。
  换行 / 对齐 / 行高 / 上下标 /
  下划线的用户合同逐句来自旧 `_draw_text`，改这些先改前端 TextView 那一侧的同一语义。
- **计算原图的EPS准备叶子（ADR 0182）**：`originaleps.prepare_scene_ps`消费完整冻结SVG和物理尺寸，经同一SVGIR与批准字体排字，准备有界PS；`epscontainer.pack_prepared_eps`仅在既有Matplotlib worker封EPS，不重新画场景、不排字、不启动外部进程。内部闭式`scene-ps/1`核SVG/PS摘要、尺寸、字节与展开预算；摘要不是任意PS的安全沙盒，不能开放成用户PS执行接口。父层不import Matplotlib，worker不需HarfBuzz/PDFium等native extras；旧live Figure/Type42及画布EPS合同不变。
  公共入口只有`pdfbackend.prepare_original_eps`→`facade.prepare_original_eps`，回payload/facts/notes，异常归公开`OriginalEPSError(code,params)`；app不import内部writer。`chartprocess`仅接固定`pack_eps`封闭动作，经原环境lease/owned process/截止时间/输入输出预算，回执核7字段、SVG/PS身份和尺寸。准备payload与动作信封各自仍受现预算，不能把叶子裸payload上限冒称端到端可发送上限；没有新任意PS/argv端点。
  精确零alpha消去、不透明ClipUnion按原序表达；部分object/group alpha、image/imported-page及SVGIR不支持的表达保留结构化拒绝，不能变不透明、丢装饰或整图栅格化。看护`tests/test_native_scene_eps.py`以独立Ghostscript/PDFium比较真实文字/装饰/几何/像素，覆盖剪裁并集、组alpha和payload边界；叶子资格不代替HTTP/界面/发行资格。
- **嵌套SVG viewport**：`svgir.svg_to_ir`经同一`svgcoord.viewbox_to_pt`解释根、symbol/use与nested svg，局部百分比/物理单位、非零viewBox、PAR、x/y及自身/祖先transform不得重复应用。overflow的静态/CSS与继承只改变同一viewport裁剪；显式clip-path替代同元素隐式overflow clip，祖先clip仍取交集，clip定义的百分比保留其定义viewport上下文。零viewport不绘制，负值/非法几何与既有字节/展开/深度预算仍拒绝，不通过拆wrapper或删除clip降保真。看护`tests/test_svgir_nested_viewports.py`以手算几何、真实Chrome与独立PDFium/GS验证嵌套百分比、实例、clip holes/union、透明度、标注/留白合成；静态安全检查只增加overflow属性，不放开URL/脚本/外部资源。
- **源产物冻结一次、核两次**：`sources.StaticSourceResolver` 只认「磁盘原件 + 无 override」，
  不跑脚本（RC-019）；带 override / runtime 素材抛 `source_needs_execution`（U08 接 worker + 回执，
  RC-017：绝不拿 materialized cache 冒充）；`read_frozen()` 在读字节那一刻核 sha256，不符就是
  `source_changed`（RC-014）。同一张图两套 override = 两条资源（key 含字节 hash + 语义身份），
  不按 stem 串用（RC-015）。不复制脚本 / 实验数据到 staging。**它不经 `app.safe_resolve`**（包含检查与存在性
  自己做），所以 app 层的 `_StaticInProject` 在它返回之后补 TIFF 支持范围那道闸（`tiffprobe.check`，issue #534）
  ——范围只有一处判据，两个后端都在它后面，见 `project-system.md`。
- **身份不另造**：`plan.compile_plan()` 的 `plan_identity` 就是 U01 的 `exportreq.render_plan_ref()`
  （04 §3 三种身份不混）；`FileResource.semantic_identity` 是 `SourceArtifact.semantic_identity()`。
- **Arrow / Shape 编译成 `Path`**（`geometry`，框空间 y 向下 + 一个 `Group.transform`）；
  `polygon_points` / `dash_pattern` 与 `web/src/lib/shapeGeometry.ts` 是严格同源对
  （`docs/rules/repo/same-origin-pairs.md`），由共享向量 `tests/golden/shape_geometry_vectors.json` 接住
  （退役前从旧 facade 记下；`tests/test_rendercore_geometry.py` 与 `web/src/lib/shapeGeometry.golden.test.ts`
  各跑一遍），两边都改的时候一起改、重录那份向量。
  ADR 0174 的描边属性（`stroke: false` 无边框、`stroke_opacity`、四种线型、`line_cap` / `line_join`、三种新端型与 `head_size_*`）同在这一对里，缺省都不写；旧文档的路径由 `tests/golden/shape_legacy_paths.json` 逐字看住。无边框又无填充的形状不出路径（IR 不收空路径）；描边 alpha < 1 的 EPS 与填充 alpha 一样逐项失败。
- **字体只认 allowlist 里的字节**（ADR 0060）：`rendercore/fonts_allowlist.json` 是唯一真值（16 张 OFL 脸：
  Liberation 2.1.5 × 12 + Noto Sans SC / Noto Serif SC 子集各一张；**CJK 脸随族**：serif → Noto Serif SC，sans-serif / monospace → Noto Sans SC，`fonts.cjk_family_of` / `FaceProvider.cjk_face(family)`，ADR 0060 2026-11-04 修订；覆盖表 `cjk` 层取两张脸的交集），身份 = sha256 + face 序号，不是族名；注册表扫目录逐个算 hash，
  不在表里的进 `rejected`、绝不当字体用；找不到脸抛 `FontsUnavailable(code)`，**不摸系统字体、不用别的脸冒充**。
  字体文件不进 git：`scripts/fetch_fonts.py` 按 sha256 取到 `src/tavotto/resources/fonts/`（`.gitignore` 挡、wheel
  `artifacts` 收回、PyInstaller `resources/` datas 带走、许可证全文同目录）；`TAVOTTO_FONTS_DIR` 是排他覆盖。
  加一张脸 = 改 allowlist + ADR 0060 §1 的限制表，`tests/test_rendercore_fonts.py` / `test_font_provenance.py`
  第四档看住。集合外的限制（没有 fallback 层、Hangul 不在、`⁻` 靠合成）写在 ADR 0060 §1，是能力边界不是缺陷。
- **用户本机字体是批准集合旁边的一条受限通道**（ADR 0164，修订 0060）：对象带可选 `source_font`（名字 + 文件 sha256 + 面序号 + 粗斜；
  `sourcefont.py` 纯模型解析；可带同族 `siblings`，用到才入场；同族没有的粗斜由写入器模拟，`GlyphRun.synth_bold` / `synth_italic`，ADR 0169 修订）时，`plan._user_faces` 经 `HbFaceProvider.user_face` → `userfonts.admit` 请本机那张脸来排版、子集嵌入。
  **只按 sha256 认**（`FontLocator`：索引在 `data_dir()/font-locator.json`，线索目录 = 解释器路径推出的 matplotlib 字体目录 + 系统字体目录），
  每次使用前重算 sha256；OS/2 `fsType` 位 1 / 8 / 9 → `embedding_restricted`（不嵌入），变量 / 彩色 / 位图 / 非 CID 的 CFF / cmap 读不出 →
  `unsupported_format`，> 192 MiB → `too_large`。任何一环不过：这一个对象回退成 `font_family` 的批准脸、`problems` 记
  `source_font_unavailable`（`reason` 取 `sourcefont.REASONS`）、**不改文档对象、不换名字相近的脸**。路径只在本机索引与内存里，不进
  problems / 警告 / 端点响应 / 遥测 / 诊断包。没有 `source_font` 的对象走的路径与 0060 逐字相同。看护 `tests/test_rendercore_userfonts.py`、
  `test_source_font_wire.py`、`test_source_fonts_api.py`、`test_font_provenance.py` 末两条。
- **native 包只在函数里 import**：pikepdf / fontTools / uharfbuzz / pypdfium2 / Pillow 自 U10 起是 pyproject 的
  `dependencies`（`requirements.txt` 是钉死镜像，`tests/test_rendercore_fonts.py` 看护两边同名同序；U06–U09 时是
  可选 extra `rendercore`），仍只在 native 适配层的函数 / 类里 import——没装时 `import tavotto.rendercore.*` 仍成功，
  `hbshaper.require()` 报 `CandidatePackagesMissing`（那意味着安装闭包不完整，不是「候选未启用」）；用例缺包 /
  缺字体一律 skip 并写理由（skip 不是绿；CI 每条腿都取字体，所以 CI 里它们真跑）。
- **可检索文字写入的三条纪律**（ADR 0060 §3，读取器实测）：一个 ActualText 段只放一个 `TJ`；`<</ActualText <…>>>`
  的分隔符按 spec 写全；缺字写 .notdef + ToUnicode 回原字 + `notdef_codes` 记数，不换脸。ToUnicode 按 cluster
  写（一个 code 记它第一次覆盖的原文），多字形 cluster / 同 code 不同原文 / 合成上下标三种情形包 ActualText。
  写入器的产物要经**不同源**的读取器验（`tests/support/pdfread.py` 纯标准库 + pypdfium2 + pdfminer + poppler），
  负例（丢 FontFile / 丢 ToUnicode / 错 GID）要在读取侧判据下真的红。
- **面板落位只有一份顺序合同**（ADR 0065，`rendercore/placement.py::place()`）：crop（顶原点归一化、相对源可见框）→
  缩放到内容框（90° 奇数倍宽高对调、填满目标框）→ 绕中心翻转 → 绕中心顺时针旋转 → 平移到目标框中心，逐句来自旧
  `_place_panel` 与前端 `PanelView`（`rotate(r) scale(±1, ±1)`）。PDF 源与位图源走同一个函数，只是可见框不同；
  `plan._panel_node` 把面板旋转四舍五入到 90 的倍数（PDF 与位图同一条）。测试里的落点期望**手算**（`tests/test_rendercore_placement.py`
  的矩阵、`test_rendercore_compose.py` 自己的归一化公式），不调 `placement` 反推。
- **PDF 输出的外来页是 Form XObject，不重画、不退位图**（ADR 0065）：qpdf `as_form_xobject(handle_transformations=True)` +
  `copy_foreign`，源页的页盒 / `/Rotate` / `/UserUnit` 全折进 form 的 /Matrix，写入器只看 `placement.visible_box()`
  ——**不再自己转、自己乘**（RC-039：恰好一次）；资源随 form 各自一份，同名 /F1 / /X1 互不相干（RC-043），同一 (资源 key, 页)
  只搬一次（按字节身份去重，绝不按名字）。面板 opacity < 1 是**透明组**（组内 alpha 从 1 起算，RC-041），镜像是 `cm` 里的
  负缩放（RC-040）——两者都仍是矢量、文字层在；`opacity: 0` 是取值不是缺席（RC-042）。注释 / 动作 / JavaScript 不进产物，
  要密码 / 坏文件 / 缺页以 `source_unreadable` 拒绝（RC-046；只有 owner 密码的按普通 PDF 导入，#516），0 字节的源在解析时就报 `source_unreadable`（`why=empty`，`sources.static_artifact` 一处，#517），不画空框。**源的编码原样照搬**（ADR 0077）：单段带过滤器的内容流
  直接用源的已编码字节（`_keep_source_encoding`，解码后与 Form 明文逐字节相同才换）；保存**不交给** qpdf 的 `compress_streams`
  （它会把带 predictor 的 Flate 图片流解码重压），只压确实没有过滤器的流（`_compress_unfiltered` → `deflate.zlib_compress`，
  XMP /Metadata 保持明文）。
- **位图源经 `rasterio.decode()`（Pillow，U07 起是 `rendercore` extra 的直接依赖）成 `RasterBuffer`**：8 bit RGB / RGBA、
  紧凑 stride、**alpha 一律 straight**（Pillow 报 `RGBa` / `La` 的预乘图先反预乘，不许静默丢 alpha）；写成 DeviceRGB Image XObject + /SMask；8 bit RGB / 灰度 JPEG 原字节直通 `/DCTDecode`。
  **方向标记（JPEG Exif / TIFF 的 Orientation）一律照办**（2026-11-18，TVM-22EE）：画布上 JPEG 由浏览器 `<img>` 显示、浏览器按标记摆正，
  所以 `header_size` / `header_info` 报摆正后的宽高、`decode` / `preview` 回摆正后的像素；直通的 JPEG 字节不动，`jpeg_passthrough` 回
  `orientation`，PDF 写入器在裁剪之后、`Do` 之前补 `rasterio.ORIENTATION_MATRIX`（单位正方形映到自身），SVG 写入器遇方向标记改嵌摆正后的 PNG。
  PNG 的 eXIf 不认（浏览器不一致）。TIFF：Pillow 12 加载时自己摆正并删标签，解码后标签还在才补；尺寸从标签算。位图解码口径变了就加
  `preview.RASTER_DECODE_REVISION`（进 `/api/render` 缓存键），不动 `BACKEND_VERSION`。看护 `tests/test_rendercore_raster_orientation.py`。
  像素网格不变，缩放只在 `cm` 里。`raster.RasterBuffer` 是本包里一块像素的唯一形状（栅格输出也用它，ADR 0066）。
- **写入器再核一次字节身份**：`files`（`job` 里是 `sources.read_frozen()` 核过 hash 的那一份）交进来的每份字节按 sha256
  与 `FileResource.sha256` 比，不符 `source_identity`、没交 `source_bytes_missing`——与 `read_frozen()` 是有意的两道（RC-014）。
- **SVG 写入是同一 IR 的另一载体（X03）**：`svgwriter.write_svg` 支持 Path / Group / clip / Image /
  ShapedText，物理尺寸用 pt、viewBox 与页同尺寸；页面外层只翻一次 y，组矩阵与 paint order 原样保留。
  **文字默认保留为 `<text>`（ADR 0144，`text_policy=text`）**：每个 shaped run 一个 `<text>`，真实 Unicode（来自 cluster 原文）、
  批准脸真实族名 + 回退链（唯一出处 `svgfonts.py`）、**每个 run 只一个起点 `x`**（逐字形 x 会被 Word「转换为形状」打散）、`xml:space=preserve`；还原不出可靠 Unicode 的 run
  （无 cluster 原文 / `.notdef` / 字体不覆盖 / 私用区 / 控制符）**逐 run 退回轮廓**并计 `text_fallback_runs`，不让整份失败。
  `text_policy=outlines` 保留为 `write_svg(..., text_policy="outlines")` 的内部退路：字形由批准脸的 fontTools 轮廓按已有
  gid / advance / offset / rise 落笔，不重新 shaping、不找系统字体。两种策略都不伪称字体嵌入（`embedded=false`）。零宽 PDF hairline 无等价 SVG
  表达时结构化拒绝。图片经既有解码与预算，PNG / JPEG 内嵌、TIFF 转 PNG，保原像素网格与 straight alpha。
  **给 Illustrator 精修（ADR 0208 §七之三，2026-11-27）**：画布载荷带 `name` / `group_path`（组 id 链）/ `group_names`（可选）与剪切蒙版的 `group`，
  `plan.compile_page` 在 `CompiledPage.svg_page` 里另攒一页——文档的组 = `Group(semantic=True)`（只归类，不放变换 / 不透明度；剪切组的蒙版挂在组上、
  同一轮廓只写一个 `<clipPath>`）、对象名 = `Group.label`；**只有 `write_svg(rp.svg_page or rp.page)` 读它**，PDF / EPS / 位图一律用 `page`
  （蒙版照旧逐对象复制，逐字节不变；没有组也没有名字时 `svg_page` 是 None）。`svgwriter.xml_id` 是名字 → `id` 的唯一出处（合法名原样含中文、空格 → `_`、
  不合法字符 → `_xHHHH_`、数字 / `.` / `-` 开头与 `tavotto-` 开头前补 `_`、整份文档唯一加序号）。没有作用的包装组（恒等变换、不透明度 1、无蒙版、无名字）不写；
  一个文字对象 = 一个 `<text>`（填充、名字、旋转都在它自己身上），有上下标 / 字体回退的几段 = 一个以对象名命名的组。`svgfonts.family_list` 第一个族写真实字体
  （Liberation Serif / Sans / Mono → Times New Roman / Arial / Courier New，批准族名紧随其后；中文按 `sys.platform` 写系统字体）。
  **导出的 `id` 可以是中文**：`svgcheck.parse_svg` 缺省仍只认 ASCII id（matplotlib 的 `set_gid` 照旧经 `repair_worker_ids` 改名），只有读我们自己写出的 SVG 的口子显式传 `unicode_ids=True`——写入器封口、`inspector.observe_svg`、`artifactinspect.svg_vector`，以及把它导回来 / 拖进来当素材的 `svgimport._parse`、`svgasset.inspect_bytes`、`svgir`。放宽的只是 `id` 属性本身：任何引用（`url(#…)` / `href` / CSS 选择器）仍只认 ASCII 名字，指向中文 id 的引用结构化失败（`tests/test_svg_export_groups.py::test_unicode_ids_are_inert_markers…`）。
  看护：`tests/test_svg_export_groups.py`（共享样本 `tests/golden/svg_export_groups.json`，前端 `lib/svgExportGroups.golden.test.ts` 用真实 `toExportObjects` 写）。
  PDF 来源的 ImportedPage 要输出 SVG，能力**按来源有条件成立**：`FileResource.svg_sha256` 必须来自已核验的同 Figure 对，
  写入器再次核 canonical 源与 companion 的字节 hash；只有第一张源页，opaque PDF 明确拒绝、不解析成猜测的路径、
  不自动栅格。导入 SVG 的 viewBox 归一到源可见框后复用 `placement.place()`，crop / rotation / flip 顺序不另写一份。
  每个实例前缀化所有 ID 与内部引用，CSS 选择器限定在该实例内，组 opacity 不分摊给 children。
  导入伴随件里的 `<text>` 在 text 策略下原样保留（`imported_text_elements`），outlines 策略下仍以 `svg_source_text_not_outlined` 拒收。
  配对生成、`require_built` 与持久化约束分别在 `export-pipeline.md` / `layout-versions-and-documents.md`。
- **普通静态 SVG 是冻结的原生页资源**：`ir.is_native_svg(kind, origin)` 只准入 static / declarative 的 SVG，
  不扩 `FILE_KINDS` 或位图 Image 闭集，不放行无配对的 execution SVG。static SVG 的 `FrozenSource` 表示是自身，
  禁止再挂 companion；原始字节摘要仍由 `SourceArtifact` / `read_frozen` / writer 两道核验，不伪造 receipt。
  `svgasset.snapshot` / `inspect_bytes` 统一有界读取、安全检查与物理 pt；惰性 DOCTYPE 只沿既有精确规则移除，校验表示不替代 raw SHA。
  PDF 经 SVGIR 与同一 PdfWriter 生成 Form，嵌套 child 共用父文档的 `raster.DOCUMENT_MAX_PIXELS` 累计，不能逐 SVG 重置。
  放置以固有物理 frame 为源框，非零 viewBox / PAR 仍由源解释；crop / flip / rotation 只经原 placement。
  static SVG 在 PDF 与组装 SVG 中都保留外层物理框 clip，不能用可被源 CSS 覆盖的 overflow 属性代替；源内部 overflow 不改。
  SVGIR 的 notes 进入原 warnings；gradient / mask / pattern / marker 等尚不能转换的表达按格式失败，不把静态准入当作全 SVG 支持。
  看护：`tests/test_static_svg_canvas.py`、`tests/test_static_svg_overflow.py`。
- **SVG 安全与检查共用一处（X03）**：纯标准库 `svgcheck.parse_svg` 是导入和 `inspector` 的有界 XML / CSS 闸，
  拒绝 DTD / entities / 脚本 / 事件 / 外链 / 远程字体、危险 CSS，以及重复、悬空、循环资源引用；内嵌图片也受预算。
  只在可信 worker 生成边界、hash 冻结前允许两种规范化：移除精确匹配的 Matplotlib 惰性 DOCTYPE；被闸拒收
  时按 `svgcheck.repair_worker_ids` 给语法外 / 重复的 id 改名（用户 `set_gid("面板 A")`；引用只在 href / `url(#…)` / 选择器 id 记号这些结构位置跟着改，
  重复者让给第一个，选择器点名重复 id 时不改），改完仍过整道闸。
  任意导入文件不借这两条放行（`parse_svg` 本身照旧拒收）。
  可信 worker 生成与 `svgasset` 静态读取只复用 `strip_matplotlib_doctype` 移除精确惰性声明，raw 身份不换；自定义 DTD / entity / subset 仍拒绝，其他导入路径不得自行剥离放行。

  `parse_svg(comments=[…])` 只是旁录 XML 注释（`(父元素, 文本)`，计入 `max_text_chars`，不进树、不改验证），唯一调用方是
  `svgaxes.guess_axes` 读轮廓化刻度数字（ADR 0182 §自动识别坐标轴）。
  外部 SVG 导入成可编辑对象（ADR 0189，`svgimport`）只经 `parse_svg(tolerant=True)`：多删的只有没有内部子集的公共 SVG DTD、编辑器私有
  命名空间与 metadata、无作用的 CSS 声明（`_INERT_CSS`），**安全规则一条不放**；导入另用更紧的 `svgimport.IMPORT_BUDGET`。不许在别处另起
  XML 解析器读外部 SVG。看护 `tests/test_svgimport_security.py`。
  `svgwriter` 封口前再验整份组装结果，`inspector` 重新打开成品读物理尺寸、viewBox、轮廓 / 图片等字节事实。
  轮廓策略不把字体嵌入或文字检索判为 verified，text 策略也不判字体嵌入（只核 `font-family` 的首选族）；这也不等于已通过 Office 插入 / 重开 / 转 PDF 兼容性验证。
  看护：`tests/test_rendercore_svgwriter.py`、`tests/test_rendercore_svginspect.py`、`tests/test_worker_svg_pair.py`。
- **native（PDFium）调用只在 render child 里，父进程一把锁串行**（ADR 0066，`renderchild.py` / `renderhost.py`）：probe / size /
  render / inspect 四种 op 都经 `RenderHost`（只要可见尺寸的调用走 `size`：`FPDF_GetPageSizeByIndexF` 不加载页、不解析内容流，
  与 `probe` 的尺寸逐项相同）（一个进程一个 child，`renderhost.shared()`；有界等待队列 `max_waiting`，
  满了立刻 `render_queue_full`——背压不堆积）；像素预算**父子两侧都判**（整页超过单张预算时按行带渲染：`banded.py`，带高只由宽度定、上下各多渲 `BAND_OVERLAP` 行只交中间、每带受单张预算、整页另有 `max_total_pixels`，预算以内一律整页一次、逐字节同从前，ADR 0077 P2）；每请求一个 deadline 管到底（等锁超时不打断正在忙的 child），收响应到点 kill → `wait()` reap →
  本次 `render_child_timeout` → 下一次自动重启；child 崩溃 / 外杀 → `render_child_died` → 下一次重启；起不来（exe 不在 / 冻结产物命令写错）→ `Popen` 的
  OSError 翻译成 `render_child_spawn_failed`（结构化，job 落到该格式的 `format_failed`）；像素文件的长度核对与
  整个 `RasterBuffer` 的构造都在 `request()` 的**锁内**做（`verify` 回调），bytes 对得上而尺寸不成一张图同样是
  `render_child_protocol`，说谎的 child 在释放锁之前就被 kill + reap；`close()` 之后一定 reap。
  dpi 是**物理**密度：位图尺寸 = PDFium 尺寸 × `/UserUnit` × dpi / 72（与 probe 同一次乘）。child 里 doc / page / bitmap 在 `finally` 关，像素在关之前**直接从 native 缓冲写进文件**（ADR 0077 P1，不再先复制成
  `bytes`）——父进程读回的是它自己的字节，`RasterBuffer` 不共享 native 句柄。`RLIMIT_AS` 只在 Linux 生效（macOS 内核不强制、Windows 无 resource），像素预算是那两处唯一护栏——不假装。
  child 是应用运行时的一部分，绝不装进用户的科学环境；冻结产物里同一个 exe 以 `--render-child` 再起自己
  （`renderchild.child_argv()`；配方 `scripts/dev/u07_freeze_child.py`，产品打包 / 签名归 U10 / U11）。
- **PNG 与 TIFF 从同一个 `RasterBuffer` 编码，RasterBuffer 只从 Canonical PDF 来**（RC-052 / RC-053）：`job.produce`
  一定把 PDF 写进作业临时目录（要没要都写），要了 PNG / TIFF 就把它交给 child 按 `ppi` 栅格**一次**，`raster.encode_png`
  与 `raster.write_tiff`（复用 ADR 0046 的纯标准库 `tiffwrite.py`）吃同一份 `samples`；两个编码器都经 `tavotto/deflate.py`
  并行、有界地压（ADR 0077 P1）：TIFF 逐字节不变，PNG 像素不变、压缩流字节确定且与线程数无关（一块以内同旧）；白底 RGB、透明底 RGBA
  （straight alpha，PNG 色型 6 / TIFF `ExtraSamples = 2` 同义）；尺寸 = `round(pt·ppi/72)`，报出去的就是 buffer 的尺寸；
  dpi 未知不写（不编一个数）。同一 buffer 的两个文件规范解码后像素**必须逐个相同**（精确，03 §6）；跨 renderer 只比
  几何再比固定读取器的图像，按 case 记阈值、不自动位移对齐（`tests/test_rendercore_calibration.py`）。child 起不来 /
  超时 → PNG / TIFF 各自 `format_failed` 带 `raster_code`，PDF 照常；PDF 没写出来 → 位图无从栅格，不拿旧文件冒充。
- **预览缓存的键是内容身份，不是 mtime**（`rendercore/preview.py`，RC-061）：`sha1(源 id | 内容 sha256 | 页号 | 宽 | 背景 |
  rendercore 名-版本 | PDFium 版本 | 字体政策版本)`——换 build / 换字体集合旧预览不命中；同键并发只渲染一次（每键一把锁、
  锁表封顶，淘汰只看登记使用者数——拿到手还没 acquire 的也算在用）；临时文件（.png 后缀）+ `os.replace`、Windows 撞读者句柄退让、零字节重建；`prune()` 只删成品 `<sha1>.png`（在飞的
  `.part.png` / `stage.*.src.part` 不碰；任何线程的 `get()` 正要交出去的那张从算出键到 return 都钉着、谁的 prune 都不删，pruner 串行）；hash 与渲染绑在同一份字节上——源先一次读成缓存目录里
  的不可变副本（边抄边算 sha256，`.src.part`，用完即删），child 渲染的是副本，算键与渲染之间源被换掉哪怕又换回去都影响
  不到这张预览；**位图素材（PNG / JPEG / TIFF）不交给 PDFium**（它不认，`Data format error`）：副本没有扩展名，类型从源路径取（`rasterio.kind_of`），在父进程经 `rasterio.preview()` 解码（解码前按 `SOURCE_MAX_PIXELS` 记账）缩放、白底合成，只有 PDF 进 child；身份分块算不整个读进内存；**命中快路**（ADR 0077）：文件指纹（`sources.file_fingerprint`）与上次抄副本时相同**且**成品在，
  就用那次副本上算出的 sha256 算键、直接交出成品——不抄、不读源；快路**从不渲染**，其余一切走副本路；**同一个源的副本路串行**（每源一把 staging 锁、与每键锁同表，锁序 staging → 每键；#489 第 4 条）：拿到锁先复查快路，排在前面的刚渲完的直接交出，同一时刻一个源最多一份副本；**异常抛出**，不返回空白图 / 旧图。U07 不接 `app.py`；U08 把候选下的 `/api/render` 接到这里（ADR 0067），`source_sha1` 的 (mtime, size) memo 留在 PyMuPDF 路——这里的身份从副本上算；指纹快路复用的是副本上算出的那个 sha256，不是 memo 出来的身份。
- **派生值按文件指纹复用，身份仍是字节 hash**（ADR 0077，`sources.FingerprintMemo`）：`file_fingerprint` = (设备, inode, 字节数,
  mtime_ns, ctime_ns)，**Windows 上不复用**（`st_ctime` 是创建时间，看不见改写；指纹恒为 None），只决定「能不能复用已经算出来的派生值」（`probe_asset` 的尺寸、预览键里的内容 sha256），从不进身份——冻结 / 写入 /
  渲染一律按 sha256 核。**最后一次改动离现在不到 `RACY_WINDOW_NS`（2 s）的不记**：时间戳按 tick 走（Linux ~ms、Windows ~16 ms、FAT 2 s），
  同一 tick 里的等长改写指纹相同（git 的 racy clean）；失败不记；`probe_asset` 每次回新 dict。用例里要量复用的，把 mtime **往回**拨
  （往前拨会落进「刚改过 / 来自未来」，快路根本走不到——这条假绿抓到过一次）。
- **冷启动预热**（ADR 0077）：`pdfbackend.warm()` 装载实现之后，实现若有 `prewarm()` 就交给它；候选在后台线程里起 child、建字体注册表、
  载 CJK 脸。失败只记日志，同一个错误在第一次真用到时原样抛出（不静默回退）。预热线程是 daemon，但 `prewarm()` 同时登记 atexit 回调
  `_stop_prewarm`（#641）：原生那一段（字体注册表 + 第一次排版：import pikepdf / uharfbuzz，pikepdf 是 nanobind）只在锁里、先查取消标志再进；
  回调立取消标志再拿一次那把锁——返回之后线程要么做完了原生那段、要么永远不进去。**不是有界 join**：ping 能等到 child 超时（60 s），
  join 超时后线程照样会走出 ping 进原生段（Codex #644）。解释器收尾时 daemon 线程被强制退出、穿过 C++ 栈帧，py3.10 Linux 上 abort / SIGSEGV；
  atexit 跑在收尾之前，还停在 ping 里的线程只在标准库的锁 / 管道上等。启动时起的其它 daemon 线程
  （三个清缓存、更新检查、项目 watcher、render-child-reader）只跑标准库，不进 C++ 扩展，不需要等。
- **PDFium 的 PNG 跨平台像素不同、同平台可复现**（ADR 0055 §7）：`evidence/u07/u07_pdfium.png` 是 macOS arm64 基线，
  `foundation-u06-rendercore.yml` 三平台只记各自的 sha256、**不判相等**；判的是 `u07.pdf` 逐字节相同与 truth 里的像素
  采样点；pdftotext 一律显式 `-enc UTF-8`（U06 的教训）。
- **接 ExportJob 只给 `produce`**（`rendercore/job.py`）：作业生命周期一字不改；给不出的格式逐项 `format_failed`
  且 `error.params.unsupported` 带操作与理由，写入器的 `WriterError` 与 child 的 `RenderChildError` 也落到这一档；
  编译期事实（缺字 / cjk 脸 / hidden）进 `job.warnings`；冻结源在写入前 `read_frozen()`。U06 / U07 里 `app.py` 不 import 它。
- **facade 接线（U08 接入、U10 起是唯一实现即默认，ADR 0067 / 0072）**：`rendercore/facade.py` 是 pdfbackend 契约的实现（20 项同签名 +
  Canvas 面适配器；对拍表在模块头），由契约层 `pdfbackend/__init__.py` 按 `TAVOTTO_RENDER_BACKEND` 选中；
  进程级共享三样：字体注册表 `facade.provider()`、render child `facade.host()`（= `renderhost.shared()`）、
  预览缓存 `facade.preview_cache()`。产品导出路（`app._export_produce`）的 `scope=canvas` 走
  `job.produce` + `sources.ExecutionSourceResolver`（带 override / runtime 素材由当次 worker 现画并附回执：
  `receipt.from_worker` / `from_native_session` → `receipt.source_artifact_for`，`origin=execution` 必核；
  磁盘原件不跑脚本），`scope=original` 经契约层的 `original_*`；EPS 报旧路同一个稳定码 `eps_not_for_canvas`；
  作业生命周期 / 写回事务 / 命名预留 / 覆盖 / 取消提交点全是既有权威，一份不复制。`/api/render` 走 `PreviewCache`
  （队列满 503）；`reset_projects(wait=True)` 收 child。**生成物**（U10 起只有一套、落在默认位置）：
  `pdfbackend/canvas_coverage.json`（`gen_canvas_coverage.py`，`primary` = 12 张 Liberation 脸的交集）与
  `tests/golden/glyph_plan_vectors.json`（`gen_glyph_plan_vectors.py`）；与退役前旧表（批准资产
  `docs/implementation/tavotto-foundation/evidence/u10/` 下的 `*.pymupdf.json`）的差异是闭集
  （`tests/test_rendercore_glyph_vectors.py`：⁵ / ₂ 进 primary、⁻ / 😀 / 𝛼 变 missing、fallback 27 610 个码位 → 0）。
  **对拍纪律**（U08）：旧契约用例在候选下逐字重跑，14 条实现特定断言各带替代证据；U10 切默认后普通测试就是
  「在新实现上跑」，14 条逐条处置（ledger `candidate_parity.deselected[*].u10_disposition`，
  `tests/test_foundation_facade_ledger.py` 钉着 deleted 的不许还在、migrated / kept 的必须在）；用户合同一条不删。
- **有限产物验证（U08，ADR 0068）**：`rendercore/inspector.py` 重新打开**封口的** staging 文件量事实（PDF 页盒 / 旋转 /
  UserUnit → 可见尺寸、内容流普查、字体声明 vs 实际用到、抽回来的文字层、位图有效 ppi = 像素 ÷ 累计 CTM；PNG 逐块 CRC /
  IHDR / pHYs；TIFF IFD / 条带 / 分辨率标签），manifest 的 `plan`（生产者填，候选路 `job.plan_facts()`）/ `observed`（只来自字节）/
  `policy` 分开；四值判据 `verified / failed / unknown / not_applicable`，**unknown 不是 verified**。两档政策（D08）：`standard`
  只要求完整性 + 核心尺寸、可选项 unknown / failed 只写说明；`strict`（请求 `inspection.mode`）必需项失败或 unknown 都阻断，
  阈值只从 `profilestore.resolve_spec` 的规范来。钩子在 `exportjob.run(inspect=)`：`produce` 之后、**提交点之前**，拒绝的换成
  `artifact_rejected` 不发布，合格的带 `Output.manifest` 发布（发布只是 `os.replace`，字节就是核过的）。内容流遍历有预算
  （深度 / Form 数 / 指令数），耗尽 → 全 unknown；客户端的样式检查报告从不进检查器；检查器自己炸 → `uninspected()` 全 unknown。
  没有 pikepdf 的机器 PDF 走 `probe_asset` 基本观测（完整性 + 尺寸），其余 unknown 并写明。生产者没交计划半张
  （MCP 直出路 / 别的生产者）时文字层是 unknown / not_applicable，不显示成绿。
  可选项 `glyphs`（`.notdef` / LastResort = 缺字方块）与不影响 verdict 的 `advisories`（Type 3 字体、有脚本的图整张是位图）
  见 ADR 0068 §6。
- **四身份、来源段与公开投影（U09，ADR 0070）**：`rendercore/identity.py`——`semantic` = `plan_identity`、`render` =
  semantic + 后端 build + 栅格器与版本 + 字体政策版本（`identity.fonts_policy_version()`，与预览缓存键同一份）+ 像素参数、
  `artifact` = 封口字节 sha256（**绝不**再写进文件）、`run` = 作业 id（不进前三个）；不知道的一维写 None 不省略键。
  manifest 多 `identity` 与 `provenance`（源产物公开身份、回执公开事实 `receipt.public_facts()`、节点表：画布对象 id +
  实例序号，同一份源放两次是两个实例，外来页 `internal=unknown` 不编造，有界 `job.NODES_LIMIT`）；执行侧源随附
  `FrozenSource.receipt`；MCP 直出路经 `engine/artifactinspect.execution_provenance()` 用同一份算法补齐（源是这次执行的
  Figure，`kind=figure`，semantic 对格式不变）。**可以离开本机的只有 `inspector.public_projection()`**：身份与结论，
  不带 notes / `plan.text` / 对象框 / `source_id` / 节点 id / 路径 / argv；本轮不写 XMP，将来 XMP / 报告 / 遥测要带产物身份
  只许带它。故障阶段：`job.produce` 在 `compile` / `compose` / `raster` 各自 `job.trace.mark / fail`（ADR 0071）。
- **默认就是它（U10，ADR 0072）**：`pdfbackend.BACKEND_DEFAULT = rendercore`、`BACKENDS` 闭集只有这一项；
  旧实现模块 `pymupdf_backend`（`pdfbackend/` 下）已删除，`TAVOTTO_RENDER_BACKEND=pymupdf` 是 `backend_retired` 错误不是回退。
  前端读的覆盖表就是这里的表；产品包（wheel artifacts / PyInstaller `resources/` datas + `collect_dynamic_libs("pypdfium2_raw")`
  + `collect_all("pikepdf")`，冻结入口 `packaging/entry.py` 先分派 `--render-child`）带全部依赖与字体；facade 20 项
  的终态记在 `docs/implementation/tavotto-foundation/U00_FACADE_LEDGER.md`。旧默认字体（Times-Roman 等 base-14）
  到 Liberation 的布局政策在 ADR 0073：位置 / 内容 / 框尺寸保持、advance 相同、基线按批准量变、旧项目不重排。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 纯模型只许标准库、整包零 `import pymupdf`、与 `pdfbackend` / worker 互不 import（importgraph 层规则）
- IR 就是 PDF 空间（pt、左下原点，y 向上），毫米 → IR 只在 `plan.compile_page()` 换算一次
- `ir.validate()` 挡 NaN / 非正尺寸 / 不可逆矩阵 / 悬空资源
- `CAPABILITIES` 声明 unsupported 的操作写入器必须结构化拒绝
- 文字量宽与落笔同一份 shaped plan、没有 fallback 脸
- 字体只认 allowlist 里的 sha256、不摸系统字体、文件不进 git
- 原生包只在函数里 import、用例缺包 / 缺字体 skip 并写理由
- 一个 ActualText 段一个 `TJ`、缺字写 .notdef 不换脸
- 静态源不跑脚本、读前核 sha256
- 面板落位顺序只在 `placement.place()`（crop → 翻转 → 顺时针旋转 → 填满）
- 外来页是 Form XObject（页盒 / Rotate / UserUnit 由 qpdf 折进 /Matrix、恰好一次）、opacity 是透明组、镜像是负缩放、不退位图、源编码照搬
- 位图源经 `rasterio` 成 straight-alpha 的 `RasterBuffer`，两级像素预算在解码前记账
- 写入器再核一次字节 sha256
- PDFium 只在 render child 里、父进程一把锁串行 + 有界队列、超时 kill/reap/重启
- PNG 与 TIFF 从同一个 RasterBuffer 编码、只从 Canonical PDF 来
- 预览缓存键 = 内容身份 + 后端 build + 字体政策 + 像素参数，异常不给空白图
- 派生值按文件指纹复用、不当身份
- PDFium PNG 按平台分基线
- `facade.py` 是契约的唯一实现、U10 起即默认（20 项同签名，ADR 0072），`TAVOTTO_RENDER_BACKEND=pymupdf` 报 `backend_retired`、不静默回退
- 「不可用」只经 `UNAVAILABLE_ERRORS` / `pdfbackend.is_backend_unavailable` 暴露
- 执行侧源经 `ExecutionSourceResolver` 附回执、`origin=execution` 必核
- 覆盖表 / 向量与退役前旧表（`evidence/u10/*.pymupdf.json`）的差异是闭集
- U08 的 14 条 deselect 已在 U10 逐条处置（台账 `u10_disposition`）
- `inspector.py` 重新打开封口产物量事实、plan / observed / policy 分开、unknown 不是 verified、standard 只拦完整性与尺寸、strict 必需 unknown 也拦、钩子在提交点之前、阈值只从出版规范来
- 成品 PDF 的实际字号（`observed.text_size`，2026-11-23）：每段看得见的文字的 `Tf` × 文字矩阵 × 累计 CTM × 页面 `/UserUnit`（缺省 1；只乘在字号上，页面尺寸另算、不叠加）；Form XObject 继承调用处的字体 / Tf 字号 / Tr 渲染模式，画完调用方状态不变；不画的文字、em 不明的 Type 3、退化矩阵各自计数，不冒充量过。检查项 `text_size`（ADR 0203，2026-11-23 Accepted）：PDF 检查项闭集 = integrity / size / carrier / fonts_embedded / text_layer / image_ppi / clipping / text_size；判据是 `text_size_verdict()`，下限只取出版规范的 `min_effective_font_size_pt`、容差 `profiles.FONT_FLOOR_TOL_PT` 由 `engine/artifactinspect.py` 交进来，检查器里不写 pt 数；没有下限（standard 不带规范、中性底为 0）是 `not_applicable`（没被要求检查，不拖低总体结论），有下限却量不了才是 `unknown`；**两档政策都不是必需项**（failed 只写进说明，不拦导出）；`summary()` 只多带 `text_size: {reason, min_pt, floor_pt}`，`public_projection()` 只经 `checks` 带四值；SVG 不做（看护 `tests/test_rendercore_text_size.py`、`tests/test_export_text_size_e2e.py`）
- HTTP 与 MCP 两个导出入口接的是同一份 `engine/artifactinspect` 接线，回执里的 `manifest` 原样带出、未核验不说成已核验
- 四身份并列（run 不进 semantic / render，artifact 不回写进文件，字体政策版本进 render）
- `provenance`（源 / 回执公开事实 / 节点表：对象 id + 实例序号、外来页 internal=unknown、有界）
- 离开本机的只有 `inspector.public_projection()`（不带 notes / 文字行 / source_id / 路径）
- MCP 直出路经 `artifactinspect.execution_provenance()` 同一份算法

看护（速查表原「看护」列里、上文没有逐字点名的用例）：`test_rendercore_plan.py`、`test_rendercore_typography.py`、`test_rendercore_job.py`、`test_rendercore_evidence.py`、`test_rendercore_raster.py`、`test_rendercore_renderchild.py`、`test_rendercore_rasterize.py`、`test_rendercore_preview.py`、`test_rendercore_facade.py`、`test_rendercore_app.py`、`test_rendercore_sources.py`、`test_rendercore_inspector.py`、`test_export_inspection.py`、`test_mcp_export_inspection.py`、`test_export_phase_labels.py`、`test_export_identity.py`、`test_foundation_join.py`、`test_retirement_scan.py`、`test_compose_text.py`、`test_compose_arrow.py`

## 验证（2026-09-25 迁自 `src/tavotto/AGENTS.md`「验证」，#608）

速查表那一节只留一行指向这里；下面是原文，一字未改。

- 改了 `rendercore/` 的字体 / 写入器 / render child / facade / 契约层 / 导出接线：先 `python scripts/fetch_fonts.py` 取批准
  字体（不进 git；缺了 rendercore 用例 skip，skip 不是绿），再跑 `tests/test_rendercore_*.py` 与旧契约用例
  （`test_export_pipeline.py` / `test_compose_text.py` / `test_glyph_plan.py` …——U10 起默认就是 RenderCore，普通测试就是对拍）
  与 `tests/test_retirement_scan.py`（应用闭包零 pymupdf 的三把尺子）；改了批准字体集合 / typography 就重生成
  `gen_canvas_coverage.py --write`、`gen_glyph_plan_vectors.py --write`（差异逐条对着 ADR 0060 §1 / 0073 解释，不盲目 --write）；
  改了 evidence 的输入就重生成 `scripts/dev/u06_evidence.py --out docs/implementation/tavotto-foundation/evidence/u06` /
  `scripts/dev/u07_evidence.py --out …/evidence/u07`（PNG 是 macOS arm64 基线，其它平台看 `foundation-u06-rendercore.yml` 的工件）。
- SVG 定向验证：`tests/test_rendercore_svgwriter.py`、`tests/test_rendercore_svginspect.py`、`tests/test_worker_svg_pair.py`、
  `tests/test_svgstore.py`、`tests/test_export_svg.py`。写入器的 Chromium / Inkscape 两条独立渲染检查都明确记
  passed 或 not-run；缺包、字体、浏览器或运行条件不能算已验证。手算几何与 canonical PDF 对拍，不要求跨载体
  抗锯齿逐像素相同；安全输入、裁剪 / 翻转 / 透明组、资源隔离、字形 offset 和 hash 门禁要做反证。
  真实 Office 验证另记应用与系统版本，不能由 XML 合法或独立 renderer 成功替代。

## 速查表原要点（#815 精简时迁入，原文照搬）

速查表那一格为让 Codex 自动拼接留出余量而收成索引；下面是当时的全文，与上文同等有效。

- 纯模型只许标准库、整包零 `import pymupdf`；`facade.py` 是契约的唯一实现；离开本机的只有 `inspector.public_projection()`
