# 画布对象、标注与工作区视口

> 原文出自 `web/AGENTS.md`「项目系统与多画布（前端侧）」（2026-09-17 指导文档治理时按主题拆出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`web/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`web/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`shapeSwitch.golden.test.ts` + `tests/test_compose_switched_shapes.py`、`canvas/shapeOutline.test.tsx`、`store/workspace.test.ts`、`store/pageFit.test.ts`、`store/addPanelFraming.test.ts`、`store/addPanelEntry.test.ts`、`store/addPanelAvoid.test.ts`、`lib/panelPlacement.test.ts`、`canvas/pageOutsideMask.test.tsx`、`lib/pathGeom.golden.test.ts` + `tests/test_path_object.py`、`lib/convertToPath.test.tsx`、`lib/penTool.test.ts`、`lib/pathEdit.test.ts`、`canvas/penAndAnchors.test.tsx`、`canvas/shapeTools.test.tsx`、`lib/starArc.golden.test.ts` + `tests/test_star_arc.py`、`lib/appearance.test.tsx`、`lib/appearance.golden.test.ts` + `tests/test_appearance.py`、`e2e/cross-tab-paste.spec.ts`、`e2e/nav-audit.spec.ts`、`lib/figureElementCopy.test.ts` + `tests/test_figure_copy_source_vectors.py`（图内副本 gid 判据同源对）、`lib/figureTextClipboard.test.tsx`、`store/figureDuplicate.test.tsx`、`e2e/figure-duplicate.spec.ts`、`e2e/copy-figure-text.spec.ts`
> `web/AGENTS.md`「必守要点」压缩前原文（2026-10-24，与正文同等有效）：剪贴板主路径是原生 ClipboardEvent；类型切换一次 commit 不换 id；「适应画布」是模式；加图分层链 `addFigureToLayout` → `addPanelToCanvas` → `actions.addPanel`，权威在该细则

<!-- agents-route
sheet: web/AGENTS.md
order: 210
改到: 画布标签图层、`CanvasThumb`、标注与 `lib/shapeSwitch.ts`、混排对齐、`writeBackAnnotations.ts`、`EmptyState`、`viewportStore.fitted`、拖页面边 / 单图拖画布 `PageEdgeResize` · `frameDrag` · `figureEdgeDrag`
主题: 画布对象、标注与工作区视口 → `canvas-objects-and-workspace.md`
必守要点: 类型切换一次 commit 不换 id；「适应画布」是模式；加图分层链 `addFigureToLayout` → `addPanelToCanvas` → `actions.addPanel`
-->

- **剪贴板（2026-08-17）**：⌘C/⌘V 的主路径是**原生 copy/paste ClipboardEvent**
  （`e.clipboardData` 同步读写，`lib/clipboard.ts` 的 handleCopyEvent /
  handlePasteEvent）——WebKit（Safari / 桌面壳）不给非编辑区的异步
  readText/writeText，跨标签页粘贴只有这条路全浏览器通。keydown 层不再拦
  ⌘C/⌘V；按钮触发的复制仍走 writeText（点击是用户手势）。e2e
  cross-tab-paste.spec.ts 看护。
  **图内编辑里选着元素时 ⌘C 复制的是元素**（`handleCopyEvent` → `buildElementClipPayload`，ADR 0163）：文字元素换算成与原文字页面上重合的
  `TextObject`（`lib/figureTextCopy.ts`，字号走 `pagePtLens`、几何只认权威 manifest）写进**同一份**对象负载，⌘V / 菜单粘贴走既有的
  `consumePayload` → `materializePaste`（同画布错开 `DUPLICATE_OFFSET_MM`，与 ⌘D 共用）；不能复制的元素（曲线、色块、刻度组）也消费这次复制、
  只出顶栏胶囊「{元素名}还不能复制」。看护 `lib/figureTextClipboard.test.tsx`。
  **一份负载两种落法（ADR 0207，修订 0163 第 4、7 条）**：图内编辑里 ⌘C 写的负载在 `objects`（换算好的标注，0163 原样）之外，第一期能复制成图内副本的元素
  （标题 / 轴标题 / `ax.text` · `annotate` 的文字 / `fig.text`，判据只有 `lib/figureElementCopy.isDuplicableElement`，与引擎 `_copy_source_supported` 严格同源）
  再多一段 `elements: {docId, panelId, items: [{gid}]}`——只记 gid，落点与文字在粘贴那一刻按**当时的权威 manifest**现算；选中的有一个不能复制成副本（图例文字、刻度、3D、色条轴……）就整批不带 `elements`、只落成标注。
  **分派只在 `consumePayload`**：负载带 `elements`、且此刻是同一份文档（`docId`）同一张图（`ui.elementPanelId === panelId`）的图内编辑 → `pasteIntoFigure` → `actions.duplicateFigureElements`
  （图内副本的**唯一**创建点：一次 `setOverrides`、一条历史，写 `copy_of` 并把源上已有的样式类 override 抄给副本 gid；落点 = 源画出来的锚点向页面右下错开 `DUPLICATE_OFFSET_MM`，
  错出图外收回；**不退出图内编辑**，新副本在下一份权威 manifest 里出现后被选中，`store/figureCopySelect`）；落在别处（画布、别的图、别的文档、旧负载）或 `pasteObjects({ asAnnotation: true })`
  （右键「粘贴为标注」）→ 照旧 `materializePaste`，**含退出图内编辑**。权威 manifest 此刻不在：同图的粘贴出「还不能复制」并消费（不落成标注，免得无端退出图内编辑）。
  **⌘D / 系统菜单「创建副本」**只有 `actions.duplicateSelection` 一个出口：图内编辑里选着图内元素 = 原地建图内副本（不能复制的元素只出胶囊，不放过去复制整张图），其余照旧 `duplicateSelected`。
  副本上「隐藏」就是「删除副本」（`deleteFigureCopies`：摘掉 `copy_of` 与它 gid 上的全部修改），「恢复此元素修改」只清 `copy_of` 以外的（`restoreElementEdits`）。不开第三条创建路径。
- **默认画布名只有一个生成器** `types/document.defaultCanvasName(n)`（「Figure N」，
  2026-09-06 审计 T05）：空文档的第一张、新建、教程项目全走它。此前空文档叫
  「Fig 1」、新建的叫「Fig 2」、教程里的叫「Figure 1」，三种写法混在一行标签里。
- **「这是哪一张版」的缩略图全产品只有一份组件** `components/CanvasThumb.tsx`
  （2026-09-06 审计 T04 补做）：画布列表与**版本列表**共用它，喂进去的是
  `types/thumb.ts` 的 `ThumbObject`——内存里的 `CanvasObject` 与后端草图的公共
  最小形状（字段名逐字相同，两侧都不需要转换层）。它画的是**当前磁盘上的
  素材**，回答「哪一版」；「那一版长什么样」是版本详情里的 `LayoutSnapshot`
  （按 overrides 出图，出不来时明确标「近似预览」），两者不许互相冒充。
  导出对话框传 `exportPreview` 和完整画布对象，按图层顺序绘制全部可见对象及嵌套蒙版，跳过列表草图的数量上限。
  面板按当前修改取图，文字保留字体、字号、行距与旋转。多行框、竖排、源字体及路径文字通过 `useExportTextOutlines`
  复用导出的排字结果，加载中用本地 SVG，页签和舞台共享同批请求。画布列表与版本列表只用草图。
  「一张缩略图画几个对象 / 几个字」这两个数字**只在这个组件里**，版本列表把
  它们随请求发给后端（`/api/versions/<id>?sketch=&sketchText=`，后端的两个
  常量只是传输封顶）——写进 Python 就是同一条规则的第二份权威。
  **列表缩略图靠草图，不靠正文**：每条版本存的是整份文档，按行去取一次打开
  就是 120 份；草图是列表端点本来就已经解析出来的那份数据的投影
  （实测 24 MB 预算下 170 → 183 ms，`_version_sketch`）。
- **画布标签常驻图层**：每个打开的标签一个图层，非激活的用 canvases 快照渲染
  并 display:none——docToCanvas/canvasToDoc 共享同一 objects 数组引用 +
  ObjectView memo，切换标签 = 纯 CSS 显隐，不重建 DOM / 不重新解码图片。
- **标注**：任意角度 `rotationDeg`（面板除外；导出经 RenderCore 的 `Group.transform`
  绕中心旋转，CSS 顺时针在 PDF y 向上空间里是负角——`rendercore/plan.py` 的换算与
  旋转方向看护用例）。`rotationDeg` 落盘一律 `geometry.normalizeRotationDeg`（(-180, 180]、回 0 删字段）；
  文字标注选中时选框顶上有旋转柄（`rotateDrag.ts`，⇧ 吸 15°，ADR 0163）；对齐 / 分布 / 间距 / 拖动吸附 /
  多选联合框一律取 `visualBounds`（转出来的外接框），写回只平移 x / y，别回去拿未旋转盒；形状
  triangle/diamond/polygon/brace + 圆角/
  虚线（实 / 虚 / 点 / 长虚线 / 点划线 / 长点划线）/填充透明度；箭头 headStart/headEnd（triangle/open/bar/dot/diamond/stealth，旧 head 字段
  兼容推导，大小三档 `headSizeStart/End`）；**描边属性（ADR 0174）**：形状 `stroke: false` = 无边框（只落盘 false，
  读取只走 `shapeStrokeOn()`，无边框时填充铺满框、`shapeInset()`）、`strokeOpacity`、`lineCap` / `lineJoin`（点线强制圆头，
  `strokeCap()`），新字段缺省一律不写、描边 SVG 属性只在 `svgStroke()` 一处出（ShapeView / ArrowView / ThumbShape 共用）；
  新的低频项收进属性栏折叠行「更多」；文字下划线/行距/内边距/背景/描边。**前后端几何公式同源**
  （shapeGeometry.ts ↔ `rendercore/geometry.py` `polygon_points`/`dash_pattern`，共享向量
  `tests/golden/shape_geometry_vectors.json` 两侧各跑一遍），改一边必须同步另一边，
  pytest 从合成的 PDF 内容流抽坐标做几何级看护（`tests/test_compose_arrow.py`）。
  科研预设在 `lib/presets.ts`（纯既有对象组合）。
- **自由路径 `path`（2026-11-14，ADR 0185 §二 / §四）**：`PathObject` = `subpaths: { closed, nodes: { p, in?, out?, smooth? }[] }[]`
  （锚点与**绝对**手柄都是包围盒比例坐标，手柄可以落在 [0,1] 之外）+ `fillRule?: 'evenodd'` + 与 `ShapeObject` 逐字相同的填充 / 描边字段
  （`stroke: false` 只落盘 false）+ 与 `ArrowObject` 同名同义、只对开放子路径生效的 `headStart/End` / `headSizeStart/End`；新字段缺省一律不写。
  `x/y/w/h` 仍是权威包围盒、按**曲线实际范围**算（不按控制点，`pathGeom.segsExtent` / `fitPathBox`），缩放 / 对齐 / 吸附 / `visualBounds` /
  `rotationDeg` 全部沿用。**缺省值只从 `types/document.readPath()` 读**（手柄缺省 = 锚点、nonzero、有描边、无端型；后端 `geometry.read_path` 同一规则），
  几何只在 `lib/pathGeom.pathGeometry` 一处（相邻锚点两侧手柄都与锚点重合 → `L`，否则 `C`；开放端端型沿切线、复用 `shapeGeometry.headGeometry`，
  实心端型让描边回缩）；画布 `canvas/PathView`（命中层沿真实轮廓、填充按 `fill-rule`，描边带不窄于 `hitStrokeWidth`）与导出预览 `ThumbShape`
  共用 `PathBody`，描边属性只走 `svgStroke()`；有端型时描边 + 端型放进一个 `<g opacity>`（导出是同构的透明组，杆伸进实心端型处不叠深）。
  **前后端同源**：`pathGeometry` ↔ `rendercore/geometry.path_segments`，共享向量 `tests/golden/path_vectors.json`（`scripts/dev/gen_path_vectors.py` 重录），
  前端一侧同时断言导出载荷 `toExportObjects` 产出向量里的 `payload`。消费者逐个接上：`exportPayload` / `exportreq.ORIGINAL_OBJECT_TYPES`（app.py 写回标注的
  类型过滤也读它）/ `facade.place` / `plan._path_node` / `writeBackAnnotations`（`ANNOTATION_TYPES`，只缩线宽）/ `singleExportDoc` / `epsOpacity` /
  `exportCrop` / `CanvasThumb`（草图带 ≤64 个锚点时沿轮廓画，`app._sketch_subpaths`）/ `timelineThumb` / 图层树 `Spline` 图标 / `objectLabel`「路径」。
  **转为路径**：`lib/convertToPath.toPathObject`（纯函数）+ `store/actions.convertToPath(ids)`——**一次 commit、不换 id、数组位置不动**，形状七种与箭头的杆
  → `path`，几何取画布正在画的那一份（`shapeInset` / `shapeOutline` / `cornerRadius` / `braceParts` / `lineEndpoints` / `arrowHeads`），椭圆与圆角用
  κ = 0.5522847498 的 4 段三次贝塞尔、大括号的二次贝塞尔精确升三次；包围盒收到曲线范围，旋转对象的中心随之挪了的那一点整体补回（`fitPathBox`）。
  填充 / 描边 / 线型 / 端型字段照搬，直线与大括号写明原来的尖角。入口只有右键菜单「转为路径」（选区全能转才摆，`canConvertToPath`）与命令面板
  `convert-to-path`（同一判据）。看护 `lib/convertToPath.test.tsx`（转前后页面 mm 里双向 Hausdorff < 0.01 mm，含旋转 / 无边框 / 各端型）。
  属性栏 / 浮动栏 / 格式刷：路径与形状共用 `ShapeSection`（开放路径多出箭头那组端型控件）、浮动栏的颜色 + 线宽，格式刷形状 ↔ 路径同族互刷、只写两边都有的键；
  哪一行出现、写哪个字段只问能力层 `lib/markStyle`（组件里不按类型分支）。看护 `components/inspector/pathInspector.test.tsx`。
  已知差异（既有的画布 ≠ 导出）：大括号的导出一直是后端 `curve_segment` 的 κ 近似、画布是二次贝塞尔，40×25 mm 的大括号两者最远差约 0.5 mm；
  转为路径后导出跟画布一致（精确升阶），所以这一种转完**导出**会挪这一点，画布不动。
- **钢笔与直接选择（2026-11-14，ADR 0185 M1）**：钢笔是纯状态机 `lib/penTool.penReduce`（指针 / 按键进，状态 + 预览 + 命令出），
  画布一侧 `canvas/penController` 只换算坐标、把草稿交给预览平面（`svgPreviewStore.previewPathDraft`，覆盖层 `PathEditOverlay.PenDraft` 画）、
  完成时**一次** commit 落成 `path`（`fitPathBox`，包围盒按曲线范围）。画到一半登记成进行中的手势：Enter / Esc / 换工具 / 任何离散动作
  先按开放路径落定。直接选择 = 锚点编辑（双击路径 / Enter / 右键「编辑锚点」进，Esc 退；界面态 `store/pathEditStore`，生效只看
  `activePathEdit()`）：拖锚点 / 手柄 / 框选锚点在 `canvas/pathEditDrag`，走 `beginTxn / endTxn`，每帧从按下那一刻的对象现算
  （`lib/pathEdit`，纯函数、无界面——将来 MCP 也调它），包围盒同一次更新里重算、旋转中心的挪动整体补回。加 / 删 / 转换锚点与钢笔、
  编辑锚点注册在 `store/pathActions.PATH_COMMANDS` 一张表：命令面板、右键菜单、快捷键（P、+ / −、⇧C；Delete 在锚点编辑里删锚点）都读它的
  `available()`。直接选择没有 A 键（A 是箭头工具）。锚点框选的框是 `interaction.anchorMarquee`（细虚线、不铺底，与对象框选分开），
  拖着时锚点实时变实心、松手框即消失。工具条（2026-11-14 用户拍板）：钢笔单独一格；标注菜单是**一张**形状列表（八种都拖画、单击落默认尺寸 `DEFAULT_DRAW`），
  预设在分隔线下，没有「插入形状」那一段。
  续画：钢笔点在开放路径的端点上就从那里接着画（同一个对象、一次 commit，从起点接时落盘倒回原方向）；钢笔与拖锚点按 ⇧ 锁 45°，
  不按时吸到画布那套候选（`interactions.candidatesFor`：页面、对象、参考线、网格、图内元素中心线）与同一条路径的锚点（`pathEdit.anchorSnapLines`）。
  铅笔近似直线（#2983）：开放的一笔，整笔所有原始点到首尾弦的最大距离不超过 `STRAIGHT_PX` = 1.5 屏幕像素（`pencilController`，按缩放换成 mm 传
  `PencilOptions.straightTolMm`）就直接落成首尾两个尖角锚点的直线段（`lib/pencil.pencilSubpath`，在内核拟合与 RDP 退路之前拦下）。1.5 px 的理由：
  手抖约 0.6 px、白噪声峰值在 1 px 内，要拉直；有意画的弧线 3 px 弓形（300 px 长）肉眼可见，必须留成曲线（3 px 就是不拉直的取舍：宁少拉直不压平弧线）。
  量原始轨迹不量平滑后的；弦 < 4 倍阈值、闭合的一笔、⌥ 原样折线都不判。`anchorExtrema(sp, minGap, flatTol)`：两个手柄离弦都不超过 `flatTol`
  （`tidyAnchors` 传整理那份容差）的近直线段不在 x / y 极值处切锚点（那是浮点噪声造出来的假极值），真曲线照旧。看护 `lib/pencil.test.ts`「近似直线」。
  剪刀 / 连接 ⌘J / 平均 ⌥⌘J 进 `PATH_COMMANDS`（几何 `pathEdit.cutAtAnchors` / `joinSubpaths` / `closeSubpath` / `averageAnchors`）；
  剪刀断出来的第一段留在原对象、其余成新对象。锚点编辑时不出单选浮动栏（`ContextBar` 认 `useActivePathEdit`）。
  **线段路径选中只出两个端点手柄（2026-12-15，issue #2978）**：单个开放子路径、恰好两个锚点的 `path`（判据只有 `types/document.isSegmentPath`，
  `lib/geometry.dirsFor` 据此返回 `[]`）单选（非图内编辑、非锚点编辑）时，`OverlaySvg` 不画 8 点缩放手柄与边带，只画两个端点圆形手柄 `OverlaySvg.SegmentEndpoints`
  （与箭头 / 直线共用 `EndpointDot`，同一画法、不新造样式、无文案；方块手柄留给进锚点编辑以后）；与箭头 / 直线（`isLinear`）同族。
  拖端点 = 只移动这一个锚点、另一端在页面上不动：`pathEditDrag.startSegmentEndpointDrag` 与拖锚点共用一份 `dragAnchors`（⇧ 锁 45°、吸附照常），
  一次拖动一条历史。三锚点及以上、闭合、多子路径、多选、组仍是选框；属性栏 W/H / 旋转数值编辑不变。看护 `canvas/segmentEndpointHandles.test.tsx`。
  星形 / 弧线是两种新形状（`ShapeKind`）：星形 `sides` = 角数（缺省 5）、`starRatio` 内径比（缺省 0.382，等于缺省不写）；
  弧线只有描边（「只有描边的形状」判据唯一出处 `types/document.STROKE_ONLY_SHAPES`，后端 `geometry.STROKE_ONLY_SHAPES` 同表）。
- **填充与描边补齐（2026-11-14，ADR 0185 第二批）**：形状 / 路径 / 箭头加 `miterLimit`（缺省 10）、`dashPattern`（pt 绝对值，有它就不看 `dash`，
  也不算点线）；封闭形状加 `strokeAlign`（缺省内侧 = 外沿贴框，`center` / `outside`，内缩量只在 `shapeInset` ↔ `geometry.shape_inset`）；
  路径的 `fillRule` 有了开关。新字段缺省一律不写、导出不发；属性栏都在「更多」里（斜接上限只在尖角时出现、对齐只给封闭形状、填充规则只给有填充的路径）。
  外观命令表 `store/appearanceActions.APPEARANCE_COMMANDS`：D 默认填色描边（= 新画对象的样子）、⇧X 互换填色和描边、/ 无填充、I 吸管（工具 `eyedropper`，
  `canvas/eyedropper.sampleAt` 读点到的东西**画出来的**颜色，图内元素也行；上色规则在纯函数 `lib/appearance.applyColorSample`）。
  格式刷带上描边的全部外观。色板（本文档用过的颜色 + 最近用过）在属性栏取色面板里本来就有（`ColorPanel`）。看护 `lib/penTool.test.ts`、`lib/pathEdit.test.ts`、`canvas/penAndAnchors.test.tsx`。
- **路径查找器（2026-11-15，ADR 0185 M2）**：几何只在 WASM 内核（`vecops/` → `web/src/lib/vecops/vecops.wasm`，按需加载器
  `lib/vecops/kernel`，不进首屏；改了 Rust 跑 `vecops/build.sh` 重建，CI 逐字节比对）。规则只在纯函数 `lib/pathfinder`：参与的是路径与封闭形状
  （形状先按「转为路径」的同一份几何换），坐标进内核前把旋转算进去（结果不旋转）；结果落在**最上面那个原对象**的数组位置、原对象全删、
  沿用谁的样式谁的 id 第一次被沿用时继承、全在同一组才留组；空结果不删任何东西、不进历史。复合路径 ⌘8 / 释放 ⌥⇧⌘8、反转方向不要内核。
  命令表 `store/pathfinderActions.PATHFINDER_COMMANDS`（右键「路径查找器 ›」、属性栏排列区一行摘要、命令面板、快捷键同一份）；内核加载不了
  （内嵌画布 `VITE_VECOPS=off`、编译失败）要内核的命令灰掉、`blockedReason` 说原因。路径的 `strokeAlign`（缺省居中，只给全闭合的路径）：
  两倍线宽描边裁到里面 / 外面，判据 `pathGeom.pathStrokeAlign` ↔ `geometry.path_stroke_align`。看护 `lib/pathfinder.test.ts`（真内核 +
  `tests/golden/pathfinder_vectors.json` 金样）、`canvas/pathStrokeAlign.test.tsx`、`tests/test_path_object.py`。
- **渐变（2026-11-15，ADR 0186 第一期）**：形状与路径多两个可选字段 `fillGradient` / `strokeGradient`（线性 from / to、径向 center / radius，
  都是包围盒比例；色标 offset / color / opacity?），`fill` / `color` 纯色一直留着做旧版本的降级色。读取与框空间几何**只**经 `lib/gradient`
  （`readGradient` / `gradientGeometry` ↔ 后端 `geometry.read_gradient` / `gradient_paint`，共享向量 `tests/golden/gradient_vectors.json`）；
  画布 / 导出预览的 `<linearGradient>` / `<radialGradient>` 只从 `canvas/gradientPaint.usePaints` 出。包围盒换了（转为路径、`pathFromMm` 收框）
  用 `remapGradients` 换比例坐标；新加一处改框的写法也要过它。界面（2026-11-15 用户返工成 PPT 式色带）：渐变时那一行是「开关 + 图标下拉 + 角度（线性）+ 反向」、没有预览条、不再显示降级纯色（每次写渐变把首个色标同步进
  `fill` / `color`）；色带常显在下面、占满控件列（点空白加、拖动不越邻居、往下拖出 / Delete 删、节点是 slider），再下一行只编辑选中色标；
  径向的中心与半径在「更多」（`inspector/controls/GradientControls`，填充与描边共用一个色带）。EPS 判据 `lib/epsOpacity` 认色标透明。看护 `lib/gradient.test.tsx`、`lib/gradient.golden.test.ts`、
  `inspector/gradientInspector.test.tsx`、`tests/test_gradient.py`。
- **画布渐变柄与实时圆角（2026-11-15，ADR 0186 第二期 / ADR 0185 M3 第二批）**：两个覆盖层都在 `OverlaySvg` 里、都只在单选 + 选择工具时出现。
  渐变柄 `canvas/GradientHandles`（几何 `lib/gradientHandles`），编辑哪一侧 / 选中哪个色标与属性栏色带共用 `store/gradientEditStore`；
  实时圆角 `canvas/LiveCorners`（几何 `lib/liveCorners`）：矩形改 `cornerRadius`，路径把角烤成圆弧（锚点下标变，松手清锚点选择）。
  拖动都走 `beginTxn / txnUpdate / endTxn`。看护 `canvas/gradientHandlesAndCorners.test.tsx`、`lib/gradientHandles.test.ts`、
  `lib/liveCorners.test.ts`、`lib/liveCorners.golden.test.ts`、`tests/test_live_corners.py`。
- **形状生成器 ⇧M（2026-11-15，ADR 0185 M3 第三批）**：会话在 `store/shapeBuilder`（区域放会话里、不碰文档，退出时有改动才一次 commit），
  覆盖层 `canvas/ShapeBuilderOverlay`；几何 `lib/pathfinder.builderFaces / mergeFaces / builderPlan`（vecops 内核的分割 / 合并）。会话开着时
  `useKeyboard` 只认 Esc / Enter。看护 `store/shapeBuilder.test.tsx`。取色面板的「图内配色 / 推荐配色」在 `lib/swatches`，宿主
  `ColorFieldHost.figureColors / recommended` 由属性栏挂上；看护 `lib/swatches.test.tsx`。
- **嵌套组、组内编辑、剪切蒙版（2026-11-15，ADR 0191，即 ADR 0185 M4 第一批）**：组的结构只在对象身上——`groupId` 是**最内层**组（旧构建只认它，
  照样当一层组用）、`groupPath` 是外 → 内整条链（两层及以上才写，末项必须等于 `groupId`，对不上就按 `[groupId]` 读）、`clipMask`
  = 「我是我最内层组的剪切路径」；**没有文档级的组表**（组存在 = 有对象挂在它下面；组名也在对象上：`groupNames: {组 id: 名字}`，同组每个成员各带一份，读法 `groupNameOf`〔z 序第一个非空名字〕，图层树组行双击 / F2 改名走 `actions.renameGroup`，同组全员一次 commit）。判据唯一出处 `lib/groupTree`（链、单元、图层树、
  连续化、每组生效的蒙版、裁一个对象的蒙版链、孤立蒙版、复制换 id），别处不许再按 `groupId` 相等判「同组」。**选择按单元**：点中一个对象
  选的是它在当前这一层里的单元（`actions.groupMates / expandGroups / selectedUnits / movableTargets`，锁定按单元整组挡）；这一层由组内
  编辑的作用域决定（`store/isolationStore`，不进文档、不进历史，链上的组没了自动退回、换画布清空）。双击组里的对象先进组
  （`groupActions.enterGroupAt`），进到直接成员那一层后双击才交给对象自己；Esc 退一层（`useKeyboard`，排在工具复位之后、清选区之前），
  双击空白处全退；出口与面包屑在 `WorkspaceContextBar`（「我在改哪一层」只说一遍）。⌘G 把单元收进新组（子组整体成为成员）、成员挪成连续
  一段；⇧⌘G 只拆一层。**剪切蒙版**：⌘7 要求选区最上面那个是这一层的直接成员且 `canBeMask`（路径 / 封闭形状），建组并给它写
  `clipMask + hidden`（hidden 是给旧构建的：不画蒙版、内容不裁、对象都在）；新构建只看 `clipMask` 判生效，不看 hidden；图层树上隐藏蒙版 = 暂时不裁（`clipOff`，`toggleHidden` 切它，批量隐藏跳过蒙版）。⌥⌘7 释放（组留着），
  ⇧⌘G 拆剪切组 = 释放；删光被裁的对象蒙版还原（`actions.releaseOrphanMasks`）。画布：`CanvasStage.LayerObjects` 不画生效的蒙版、被裁的对象
  外面一层层包贴在世界原点的零尺寸 div（`clip-path: path()`，外层蒙版在外，同时裁掉命中）；组内编辑时组外变淡、不接指针。导出：
  `exportPayload.toExportObjects(objects, context)` 不发蒙版、被裁的对象带 `clip`（外 → 内的路径轮廓，形状先 `clipMask.maskAsPath`）；单图编辑
  裁这张图走 `original.clip`（`singleExportDoc.figureClipOf`，没有标注也走合成路径），写回原图时轮廓同一套换算（`writeBackAnnotations.toFigureMm`）。
  后端 `plan._clipped` 包 `Group(clip=…)`（PDF `W n` / SVG `<clipPath>` / EPS `clip`、PNG 由 PDF 栅格化），原图 EPS 由
  `epsoverlay.compose(figure_clip=…)` 裁内嵌段。轮廓同源对拍 `tests/golden/clip_mask_vectors.json`（`scripts/dev/gen_clip_mask_vectors.py`）。
  与布局组（`layoutGroups`）是两回事：布局组只按 `groupId` 认成员，这里不碰它。看护 `lib/groupTree.test.ts`、`store/groupActions.test.tsx`、
  `lib/clipMask.golden.test.ts`、`tests/test_clip_mask.py`、`tests/test_export_original_clip.py`。
- **变换面板（2026-11-15，ADR 0185 M4 第二批）**：几何唯一出处 `lib/transform`（参考点、`visibleBounds`、`scaleObject` /
  `rotateObjectAbout` / `reflectObject` / `skewObject` / `applyTransform`），写入 `store/transformActions`（一次 commit、同 id、同数组位置，
  锁定按单元跳过），偏好与「上一次变换」`store/transformPrefs`。属性栏 `inspector/TransformSection`：参考点在 X / Y 之间、等比锁在 W / H 之间，
  不加行；选区恰好是一整个组时按整组看得见的范围（剪切组 = 蒙版）整体变换。**所有「选区的框」**（`OverlaySvg` 联合框、浮动栏落位、
  `MeasureChip`、标尺选区带、缩放到选区）都用 `visibleBounds`，剪切组的选框描蒙版、不给被裁对象的单个缩放手柄。镜像 / 倾斜只写旧字段（不对称
  形状与倾斜对象换成路径），所以导出端不用改。⌘D 是「创建副本」，副本被挪 / 转过后再按就按同样的位移与角度差再复制（`actions.duplicateStep`）；
  ⌥⌘D 再次变换（`useKeyboard` 里排在 ⌘D 前面，⌘D 只认没按 ⌥ 的）。看护 `store/transformActions.test.tsx`、`lib/transform.golden.test.ts`、
  `canvas/primarySelection.test.tsx`、`tests/test_transform_vectors.py`。
- **SVG 导入（2026-11-15，ADR 0189）**：解析**只在后端**，而且只经受限解析器 `svgcheck.parse_svg(tolerant=True)`（与静态 SVG 素材、
  外部 RFC #1877 的场景解析同一个；不许另起 XML 解析器、不许放宽任何安全规则）——`rendercore/svgimport`，`/api/svg/import`；前端不许把不受信任的 SVG
  挂进页面去量样式，导入的文字 / 名字只当文本显示。前端只做两件事：`lib/svgImport.looksLikeSvg`（粘贴的是不是 SVG 标记）与 `placeImported`（只收认识的对象、id 与组 id
  整批换新、平移到落点）；写入 `store/svgImportActions`（`pasteSvgText` 一次 commit；`explodeSvgPanel` 原位替换静态 SVG 图，判据
  `canExplodeSvg`，右键菜单与命令面板同一个）。`unsupported` 非空一律不拆：粘贴时先当 SVG 素材、再不行栅格化（`lib/svgRaster`，`<img>`
  模式）、都不行由素材导入那条路说原因；拆图时图不动。拖进来的 SVG 文件不走这里（照旧是图）。看护 `store/svgImportActions.test.tsx`、
  `lib/svgImport.golden.test.ts`、`tests/test_svgimport.py`。
- **文字转轮廓 ⇧⌘O、复制为 SVG（2026-11-15，ADR 0189）**：字形与 SVG 都只在后端生成（`rendercore/textoutline`、
  `/api/svg/copy` 用 `svgwriter`），前端不许用浏览器字体自己描字形、不许自己拼 SVG——那样与导出不是同一份字。前端只发导出载荷
  （`toExportObjects`，裁剪不随载荷走：转出来的路径留在原组里照样被同一个蒙版裁）、落位（`store/textOutlineActions`：原位替换、
  多条成一个新组、留在原组里，一次 commit）与写剪贴板（`store/svgCopyActions`：`ClipboardItem` 收 Promise，退到 `writeText`）。
  判据 `canOutlineText` / `canCopyAsSvg` 右键菜单、命令面板、快捷键共用。看护 `store/textOutlineActions.test.tsx`、`tests/test_text_outline.py`。
- **关键对象、阵列（2026-11-15，ADR 0185 M6）**：关键对象 = 多选里再点一下（`store/keyObject.trackKeyClick`，`ObjectView` 只在「点的对象已在
  多选里」时挂上），落成「选区末位 + 排列参照 `primary`」——没有第二份状态，对齐 / 等宽等高 / 间距（`setSelectionSpacing`）都读这两样；轮廓粗
  一档在 `OverlaySvg`。阵列的几何唯一出处 `lib/array`（网格步长 = 看得见的外接框 + 间距；环形圆心在选区中心正下方），写入
  `transformActions.arraySelection`（组按单元补齐、每份一套新组 id、一次 commit）。看护 `store/arrangeExtras.test.tsx`、`lib/array.golden.test.ts`。
- **不认识的对象类型原样保留（2026-11-14，ADR 0185 的前置）**：更新的构建会往文档里写本构建没有的 `type`
  （第一例是自由路径 `path`）。判据只有 `types/document.isKnownObject`（`KNOWN_OBJECT_TYPES` 闭集）。读盘、保存、
  换画布、复制画布都不碰它（文档层本来就不按类型过滤，别加）；画布上 `ObjectView` 只画虚线占位框
  （`data-unknown-object`）、不接指针；全选（`isSelectAllTarget`）与框选不收它——所以拖不动、删不掉、复制不了；
  图层树退到通用图标，`objectLabel` 回「新版对象」。导出载荷（`toExportObjects`）不带它，`buildExportRequest`
  回 `newerObjects` 个数，非 0 时导出对话框不许开始（一行说明，`data-export-newer-objects`）——**不许静默少画**。
  写回原图只认 `ANNOTATION_TYPES` 白名单，天然不碰它。**新对象类型要比它第一次写进文档早至少一个正式版发出这条兜底**。
  看护 `lib/unknownObjects.test.tsx`。
- **画布标注的类型切换（2026-09-07，cap-shape-switch）**：矩形 ↔ 椭圆 ↔ 其它形状、
  直线 ↔ 箭头。「能不能切 / 能切成什么 / 切完长什么样」的唯一出处是
  `lib/shapeSwitch.ts`（纯函数），写入是 `store/actions.switchObjectKind`
  ——**一次 commit、一条历史、不换对象 id**（选择 / 成组 / 布局组 / 锁定全靠它）、
  数组位置不动（数组序即 z 序）。两个入口共用这一组函数、各自不许再判一遍：
  属性栏对象标题那颗类型徽标兼作切换（`inspector/ObjectKindSwitch.tsx`），
  右键菜单的「更改为 ›」（ADR 0037 的 2026-09-07 修订）。
  **只在族内互换**：`box`（矩形 / 椭圆 / 三角形 / 菱形 / 多边形 / 大括号）与
  `linear`（直线 / 箭头）——族内几何一个字不动，跨族等于替用户重画一个。文字与
  面板不参与，多选**全部同族**才给且作用于全部。字段去留只有一条判据「目标类型
  会不会读它」（`sides` 只有 polygon 读、`cornerRadius` 只有 rect 读、`head*` 只有
  arrow 读），删掉的值由撤销负责逐字段还回来。`KIND_FIELDS` 的完整性是**编译期**
  断言，不靠人记得回来改：给 `ShapeObject` / `ArrowObject` 加字段而没归类，
  `shapeSwitch.ts` 当场编译不过。磁盘格式不升版。
  导出侧是**生产者 / 消费者共读一份向量**（`tests/golden/shape_switch_payloads.json`）：
  前端 `shapeSwitch.golden.test.ts` 断言产出它，`tests/test_compose_switched_shapes.py`
  断言 pdfbackend 画得出它，**两侧都不重新实现对方那一半**。
- **混排对齐（2026-08-17）**：图内编辑态里 **shift 点画布标注**（文字/箭头/
  形状）= 加入混排选区、不退编辑态（ObjectView 的唯一例外分支）；元素检查器
  的 AlignSection 接受 `MixedEntry`（元素写 override、标注改画布 x/y），经
  `applyMixedAlign` **同一次 commit**——一条撤销回滚两边。标注框由
  `annotationAlignEntries` 换算进面板内容分数空间；面板带旋转/翻转不给条目。
- **写回原图可携带画布标注（2026-08-17）**：写回对话框勾选后，与目标面板
  重叠的标注（重叠面积最大者得、一条只进一张图）由
  `lib/writeBackAnnotations.ts` 换算成**图自身 mm**（长度类字段按显示比例
  同缩），后端 `pdfbackend.annotate_asset` 用导出合成同一组 `_draw_*` 矢量
  画进 PDF、PNG 由注好的 PDF 重栅格化（两载体同源）；只有 PNG 的素材回
  `annotations_need_pdf`。写回成功后画布原件移除（可撤销）。面板带旋转/
  翻转不支持（UI 给原因）。
- 欢迎状态一行卡都放不下时（`pickRows` 为 0）只留标题与按钮，不让内容撑出纸面。计算图表（`panel.chart`）第一次打开、还在渲染时（`lib/panelEditability.chartOpening`）不说「仅可排版」「由脚本生成的图」，占位写「正在准备图…」。
- 已作为计算图表打开的素材（`lib/chartFiles.ts`：任一画布里带 `panel.chart` 的 `fileId`）后端仍报 `layout_only`，顶栏胶囊（`figureGroup.chartsEditable`）、素材卡标签与「可编辑 / 仅排版」筛选一律按可编辑算；图还在打开时选中条与右键菜单不出「为什么不能编辑？」。
- 画布工具提示（`StatusBar.CanvasHud`）与底部工具条、通知轨同一条中线；有通知时上移让位。
- 上下文浮条（`WorkspaceContextBar`）始终一行，装不下时截断面包屑，不折行；单图编辑里给右上角的缩放胶囊留出位置，不互相遮挡。
- **首次打开的欢迎状态与批量生成（体验报告 v3.1 第 1 条，ADR 0124 修订 §八）**：空画布中央（`canvas/EmptyPickCards.tsx`）列出**这个文件夹的全部图**，清单只有一份——`lib/welcomeItems.ts`（已有的图 `visibleFigureCards` ∪ 扫描里 `role==='plot'` 且素材清单里没有它的图的脚本；**不用 `registered` 判待生成**，后端会按静态推断把没跑过的脚本也登记上）；标题计数、摆出的项数、「以及另外 N 张」、右下角「准备」卡「欢迎状态可见时不自动弹出（仍记已弹过）」都从它出（`hooks/useWelcome.ts` 的 `useWelcomeState`，素材清单已回来且恢复已落定才下结论），**计数与列出的项数恒等**。主按钮：≥ 2 项「全部添加到画布」（`store/welcomeActions.ts`：已有的图经 `addFigureToLayout` 依次加入并 `squashTop` 成一条历史；待生成的交 `store/batchPrepareStore.ts`），1 项「打开」（`openFastEdit` / 现有「打开并运行」，不先放进画布）。批量队列：并发 2、逐个 `open(…, { run: true, batch: true, show: false, placeIn })`（`batch` = 不抢聚焦、不走自动进入编辑）、需要回答的归「需要处理」不弹卡、409 名额满放回队列、落地只调 `addRuntimePanelToCanvas`（**不调 `openFastEdit`**、不新建 / 不切换画布；用户在别的画布上就等回到那张画布再落，目标画布没了就放弃）、`clear()` 随换项目换代。**归属**：出错 / 需要处理的脚本批结束后仍归本批（脚本 → 发起画布 + 原格，内存里，刷新页面即失效）：之后从**任何入口**（出错卡重跑、查看打开的卡、脚本列表 ▷、素材卡、AI 修复后重跑）跑成功，图回到原画布的原格（`projectPreparationStore.setPrepOwnerCheck` 让自动进入编辑让路；用户在别的画布上就悄悄切过去放完切回，状态行给「查看」；原格被占走常规避让），自成一步历史，撤销它即释放归属；用户有拖动 / 连续编辑 / 事务开着时（`gestureCoordinator` 与 `txn`，同 `useJournalV2Sync`）落图一律推迟到收尾后、条目落进文档前不算 placed；原画布删了 / 批被撤销 / 换项目 / 图已被用户手动加上则失效，不重复加。看护：`canvas/emptyStart.test.tsx`、`lib/welcomeItems.test.ts`、`store/batchPrepareStore.test.ts`、`e2e/first-open-welcome.spec.ts`。
- **空状态**：一律用 `components/ui/EmptyState`（图标+短标题+≤1 句+≤1 动作
  +≤1 条**次级文字链接**）。次级那一条只给「起步」空态用（画布空时的
  「试用示例」，走 `runTutorialEntry` 统一入口），画成裸文字链接而不是第二颗
  按钮——一屏只有一个看起来像行动的东西。**工作台的起步屏一共只有一个动作**
  （画布中央的「添加图」）：图层树 / 元素树 / 素材库 / 检查器的空态一律是
  轻量占位，一颗按钮都不配（审计 T03）。**抽屉 / 列表里的空态用一行
  `components/ui/EmptyLine`**（列表顶部一行 ink-3 灰字，2026-10-16 UI 2.0 第二轮 09；
  不放大图标、不放标题），画布为空时图层树 / 元素树的那一行只有一句话、不带动作；
  `EmptyLine` 的文字动作只留给「本来就有、且是完成任务必需」的入口（元素树的
  「加载元素清单」「选中一张可编辑的图」）。「起步屏只有一个动作、抽屉空态不放动作」不变。
- **项目就位后按文档页面适配一次视口（2026-09-06，审计 T03）**：这一次挂在
  「项目就位」上（`adoptOpenedProject`），与舞台挂没挂载无关——`CanvasStage`
  自己那次只在首次挂载时跑，而顶栏项目切换器**不经过 `phase: 'none'`**，工作台
  整个不卸载，新项目于是沿用上一个项目的缩放。
- **「适应画布」是一种模式，不是一次性动作（2026-09-13，审计 B01 / B17 / B57）**：
  `viewportStore.fitted` 为真表示视口显示的就是最近一次 `fit` / `fitAnimated` 算出来
  的落点（取景框记在模块级 `lastFit`）。**只在这个模式下**舞台尺寸变化——第一次量到
  尺寸、侧栏开合、窗口缩放——会按同一个取景框重算（`setViewRect` 里那一条）；首次
  打开的那次适配是在侧栏展开之前算的，不重算就是审计里 194% 装不下画布、空画布
  提示被挤到右缘那一幕。任何直接操纵（平移 / 缩放 / 定位 / 还原）各自
  `leaveFitMode()` 退出模式，之后尺寸再变一位都不碰——视口是用户的。**模式是每张
  画布各自的**：`canvasSession` 的会话记 `fitted`，切回来时是 → 按此刻的舞台重新
  `fit`，否 → `setView` 瞬时落回并退出模式；直写 `zoom / pan` 会把上一张画布的
  `fitted` / `lastFit` 原样留下，下一次侧栏开合就按别的画布的取景框把还原出来的视口
  重算掉。**取景算法只有 `fitTarget` 一处，所有入口（⌘1 / 打开画布 / 换页面尺寸 / 加图取景）都走它**；
  画布底部的浮动工具条显示时，单图编辑的顶部浮条在时上边距不小于 `CONTEXT_BAR_FIT_CLEARANCE`（`setFitTopClear`，图标题不被「退出图内编辑」盖住），
  下边距不小于 `TOOLBAR_FIT_CLEARANCE`（取景框底边落在工具条顶边
  之上，#770 评审 P2；`setFitBottomClear` 由 `CanvasToolbar` 随它的显示判据设，隐藏即 0、回到
  上下对称留白，适应模式里变化会按同一取景框重算）。空画布的起步提示按 `lib/emptyStateAnchor` 落在**纸面可见部分**的中心并
  钳进视口，永远不出屏。**e2e 量取景几何要等补间落定**：`viewportStore.tweening` 挂在
  舞台的 `data-world-transform` 上（`data-view-tweening`），等它消失再量；补间途中 zoom /
  pan 与刚变的页面尺寸对不上（页面尺寸是瞬间变的），量出来的「居中」是半路上的值，
  「比例已过阈值」这类条件可能被上一步的取景提前满足（#720 的 posix-e2e 偶发红）。
- **缩放到选中（⇧2 / 缩放菜单 / 命令面板 `zoom-selection`）只有一个判据与一个盒**：`store/zoomToSelection`
  的 `selectionBoxOf`——选区里没隐藏的对象按 `visualBounds` 求并，面积为 0 算没有；可用判据（菜单置灰用
  `useCanZoomToSelection`、命令面板用 `canZoomToSelectionNow`）与动作（`zoomToSelection`，⇧2 经
  `runZoomCommand('selection')`）算的是同一个盒，入口不许自己拼判据。**单图编辑与排版同一口径**（2026-10-21 取代 Codex #833 的「快编只认那张图」：单图编辑的舞台也画全部对象）：选区里没隐藏的对象求并，面积为 0 算没有；菜单与面板订阅选区，进出单图编辑口径不变。看护 `components/zoomControls.test.tsx`、`components/CommandPalette.test.tsx`、
  `hooks/useKeyboardFastEdit.test.tsx`。
- **单图编辑没有「回排版」出口；图内编辑的出口至多一颗按钮，Esc 与它同一个动作（2026-10-21，取代 Prompt Pack P01 的
  「快编出口 return / forward 两种来源」）**：单图编辑 = 画布上恰好一张图（`workspaceStore.settleMode` 推出，见
  `workflows-and-original-spec.md`），没有排版可回——第二张图进来自然切成多图排版。`WorkspaceContextBar` 只在**图内编辑**
  时摆一颗 `[data-context-back]`（`data-exit-element-edit`）：单图编辑里叫「退出图内编辑」、多图排版里叫「返回画布」，
  动作相同（`setElementPanel(null)` + 选中该面板），Esc 的最外层与它同一个动作；单图编辑且不在图内编辑时没有出口按钮、
  没有 `to-layout` 教程锚点；Esc 最外层清选区（单图编辑里标注可选了）。`fastEditFromLayout` /
  `data-context-back-kind` / `returnToLayout` 已删。`useKeyboard` 的 Esc 逐层退：版本抽屉 / 文字编辑 / 图内元素选区 /
  图内编辑 / 裁剪 / 非选择工具；输入框与对话框聚焦时（`inEditableTarget`）不抢。不要再往单图编辑里加「添加到画布」——
  `openFastEdit` 已把图放进文档。`App` 的画布标签行在单图编辑里隐藏，**但该文档还有别的画布时留着**（模式按画布各自判，
  隐藏了就切不走）。
- **单图编辑时的右栏「画布」页（2026-10-31，UI 审计 B2）**：头部讲「单图编辑 + 导出尺寸」（`useOriginalSpec`），页面尺寸降成「多图排版页面」摘要行（点开仍能改）；预设清单在 `inspector/pagePreset.ts`。看护 `canvasPage.test.tsx`。画布上方没有状态条（用户验收后去掉，保留浮动的 `WorkspaceContextBar`）。
- **单图编辑与排版同一口径（2026-10-21，取代 Codex #833「快速编辑里只认正在编辑的那张图」整组不变量）**：单图编辑的舞台画这张画布上的
  全部对象（`CanvasLayers` 不再有 `only`），所以选区里的东西都看得见，不再有「看不见的版面对象被误删 / 误取景」的前提。
  **全选**只有 `store/actions.selectAll` → `selectAllIds` 一处（⌘A、命令面板 `select-all`、画布菜单「全选」同经它），收看得见且没锁的对象；
  **删除**（`deleteSelected`）删选区；**粘贴**只在 `lib/clipboard.consumePayload`、**创建副本**只在 `store/actions.duplicateSelected`
  （图内编辑里选着图内元素时是 `duplicateFigureElements`，ADR 0207）落，单图编辑里照常——图 = 第二张 → 切多图排版，标注留在单图。**「适应」的取景框只有 `store/zoomToSelection.stageFitFrame` 一处**，动作 `fitStage()`：
  舞台双击、⌘1 / 系统菜单、缩放菜单、命令面板 `fit`、画布工具条与画布菜单全走它——单图编辑里框「没隐藏对象的 `visualBounds` 并集」（图 ∪ 标注，
  含原点，`fitRectAnimated`；曾按「(0,0) 到右下角」取景，x/y 为负时图被裁，Codex #833），排版里框页面（`fitAnimated`）；首次挂载的瞬时
  适应与双击的「框外」判据（`lib/fitGuard`）读同一个框。载入 / 切项目 / 恢复 / 切画布之后的瞬时取景是 `fitStageNow`（同一个框）。
  状态本体 `useWorkspaceStore` 与模式写入点 `settleMode` 住在叶子模块 `store/workspaceStore`（`actions` / `clipboard` 只许 import 叶子，
  否则成环，`importArchitecture.test.ts` 看护）。看护 `hooks/useKeyboardFastEdit.test.tsx`（各带排版对照组）、`components/CommandPalette.test.tsx`、
  `components/zoomControls.test.tsx`、`canvas/stageFitRect.test.tsx`、`lib/clipboardEvents.test.ts`、`store/actions.test.ts`。
- **换画布尺寸就重新取景；新加的图软上限缩放；页面外画淡（2026-09-28，用户反馈）**：
  同一份文档、同一张画布的 `page.w/h` 一变（预设、手填、横竖对调、样式预设带的页面、
  以及它们的撤销 / 重做）→ `store/pageFit.startPageSizeFit` 按新页面 `fitAnimated`，
  **不看**是否在适应模式——页面尺寸是用户对「这张画布是什么」的显式决定，旧视口已经
  对不上新页面。切标签、换文档 / 载入 / 切项目、快速编辑各有自己的适配点，订阅一律
  跳过，不抢着写视口。加图的尺寸与位置只有 `lib/panelPlacement.placePanelInPage` 一处
  （`addPanel` / `addRuntimePanel` 共用）：原图相对页面可用区域（扣安全边距）的倍数经
  `softCap` 平滑压到最多 `OVERSIZE_CAP`（1.15，用户拍板）倍，比页面小的保持 100%；
  **2026-12-08 用户裁决：新加的图缩进页面内，不再允许伸出**（等比缩到刚好装进可用区域，仍只缩不放；
  上面的 `softCap` / 1.15 溢出只作历史，`placePanelInPage` 不再用）。
  **不用阈值**——「130% 以内不缩、以上缩进页面」在阈值处必然跳变（大一点的原图放上去
  反而小一截），单调 + 连续 + 「稍大不缩、很大不超出多少」只能是一条逼近上限的曲线。
  **新图自动避开已有对象（2026-09-30，设计稿 C9）**：不是拖放落点时，`placePanelInPage`
  收当前画布上所有没隐藏对象的包围盒（`lib/geometry.visualBounds`：text / arrow / shape 的
  `rotationDeg` 转出外接矩形，面板的盒本身已是旋转后的），先在安全边距内找空位——候选是
  「某个已有对象的右边（同顶）」与「它的下方（贴左边距 / 同列）」，按阅读顺序取第一个装得下
  的（一行放得下排右边、放不下换到下一行），与已有对象、与彼此之间留 `PLACE_GAP`（3 mm）；
  右边与下方都不行才退到同行左侧 / 页面左上；**都放不下、页面空着、或图本身比页面大**
  退回下面的旧行为（居中 + 钳进页面）。**有拖放落点不避让**——那是用户在屏幕上挑的位置。
  判据只在 `placePanelInPage` 一处，`addPanel` / `addRuntimePanel` 两个 action 各传一次
  `occupiedBoxes()`，于是素材栏 / 快编栏 / 教程（`addFigureToLayout`）、选图对话框、脚本库、
  接入状态对话框、`tavotto run` 交接（`addPanelToCanvas` / `addRuntimePanelToCanvas`）全经
  同一处；新增加图入口不许自己算位置。看护 `lib/panelPlacement.test.ts`（算法边界）、
  `store/addPanelAvoid.test.ts`（入口一侧）。
  **加图自动缩放：新图绝不压住已有的图（2026-12-11，维护者「可以，自动缩小吧」）**：`lib/figureAutoFit.planFigureAdd` 是加图摆放的
  唯一入口（`addPanel` / `addRuntimePanel` / 跨画布带改动复制的 `materializePaste placeAsNew` 共用，三处都在同一次 commit 里落位）。
  顺序：① 原尺寸有空位 → 原样（上面的 `findFreeSlot`）；② 没有 → **只缩新图**（等比）进最好的空区（`bestFreeRect`：障碍外扩 `PLACE_GAP`，
  在压缩坐标网格上枚举全部空矩形，取缩放最大的），空区要像样（≥ `USEFUL_SCALE` 0.6）才用；③ 没有像样的空区 → 把画布上的图
  **重排成一个装得进页面的简单网格**（`retilePlan`：列数 1..n 里挑「最差一张缩得最少」的，各保长宽比、格内居中、只缩不放且不超过各自放进页面后的原尺寸，
  既有图按（上, 左）阅读顺序、新图排最后），重排与加入是**同一条历史**，一步撤销全部还原；④ 重排不安全（`retileUnsafeReason`：有锁定、成组、带裁剪的图，
  图放在别的图里面（面板盒重叠），或画布上有任何非面板对象——标注跟着图的位置才有意义；隐藏的不算）就不重排：退到「缩进现有的任何空区（≥ `FLOOR_SCALE` 0.4）」，
  再没有就是上面的老行为（缩一点找空位、级联偏移，从不移动已有对象）。**拖放有落点：落点不压东西就原样；压住才以落点为中心缩新图；拖放从不重排。**
  只是画布上的摆放缩放：不改页面尺寸、不碰脚本侧图幅与字号；比 一键排版 简单得多（不对齐坐标轴、不统一字号、不看期刊规范）。
  缩过东西**不悄悄**：顶栏胶囊说「缩放 100% → x%」（复用既有 `contextBar.layoutScale`，`announceAutoFit`；`addFigureToLayout` 不再用「已加入」盖掉它）；
  缩小后的等效字号仍由问题面板报。**这推翻了上面两处旧说法**：「从不移动已有对象」（现在重排可移动 / 缩放没有锁定等不安全因素的图）与
  「缩也塞不进去才级联」（现在先缩进空区、再重排，级联只剩兜底）。看护 `lib/figureAutoFit.test.ts`（算法边界）、`store/addPanelAutoFit.test.ts`（入口一侧：连加四张、一步撤销、锁定不动、拖放）。
  装得下的那一维钳进页面，比页面大的那一维在页面上居中、两边均匀伸出。这推翻了此前
  「按原始尺寸放、比页面宽也不缩」的做法；缩小后的等效字号由问题面板照常报，不在放置时
  另判。伸出去的那截由 `canvas/PageOutsideMask` 画淡（导出时 PDF 页框本来就裁掉它），
  页面轮廓压在内容之上——参考可画「页面即蒙版」，但只画淡不隐藏、不吃指针事件。遮罩是
  屏幕空间的四条 div 色带，**不用 svg**（e2e 有「舞台里第一个 svg / img」的等渲染定位）。
  **页面轮廓只有这一圈**（2026-10-07 设计审计 §10.1）：`PageSheet` 不再在世界层里画 outline（它随缩放变粗、
  与遮罩那圈画两遍）。从素材库拖图进来时舞台上有落点预览框（`CanvasStage` 的 `data-drop-ghost`），框就是
  `placePanelInPage(原图尺寸, 页面, 指针)`——与松手后 `addPanel` 落的是同一个计算；被拖的素材 id 在 dragstart
  冒泡到 document 时记下（拖动中读不到 dataTransfer 的内容）。看护 `canvas/canvasContextMenu.test.tsx`。
  - **加图是一条分层链，本条是它的唯一权威**（`asset-library.md`、`web/AGENTS.md` 引用这里，
    #706 评审 P1）：
    1. `workspace.addFigureToLayout(figureId)`——按素材 id 加，**只在当前画布去重 / 聚焦**（2026-12-11；此前按整份文档，
       打开 / 运行过的图自己占一张单图画布，于是再也加不进组合画布）：**当前画布**上已有就只聚焦（`focused`）；
       只在**别的画布**上有 → 把那一份**复制**到当前画布并留在这里（`added`）：带着它在那边的改动（overrides、裁剪……），
       克隆走粘贴的那一条路（`clipboard.copyFigureToActiveCanvas` → `materializePaste` 的 `placeAsNew`，不另写第二条），
       副本有自己的 id、按「新加的图」摆放与取景（落点 / 避让 / 缩进页面同 `placePanelInPage`，经 `frameAddedPanel`），去掉来源画布上的组与隐藏记号，
       来源画布一个字节不动，一条历史、一步撤销拿掉；哪儿都没有才按素材新建，经第 2 层（第二张进来时模式订阅切到多图排版并取景）。
       多张别的画布上都有时来源**确定性地**选（`carrySourceFor`）：**它自己的单图画布**（恰一张图）优先，其次画布顺序最靠前的。
       **`openFastEdit` 不受影响，仍按整份文档找**（「打开」是换看那一张）。素材库的「添加到画布」
       （Shift+Enter / 就近入口 / 看大图弹窗 / 右键菜单）、选图卡（`EmptyPickCards`）走这一层；
       `workspace.addFigureToCanvasAt(figureId, at?)` 是**舞台拖放**的入口（文件卡与跑过的由脚本生成卡同一条路）：语义仍是
       「再摆一张」（不去重、不聚焦），来源规则同上（本画布没有、别的画布有就带着改动复制过来，落在 `at`），没有来源（没跑过）什么都不加；
    2. `workspace.addPanelToCanvas` / `addRuntimePanelToCanvas`——拿着 `PanelInfo` / 描述符
       直接新建一张并**取景**（`frameAddedPanel`）。自己判过「文档里有没有」或本来就是「再摆
       一张」的入口走这一层：选图对话框（已有就选中）、脚本库与接入状态对话框的 runtime
       卡、接入状态对话框的磁盘图、`tavotto run` 交接（已有就选中）、舞台拖放；
    3. `actions.addPanel` / `addRuntimePanel`——**只改文档**、不碰视口。只许 `store/workspace.ts`
       调（第 2 层，以及 `openFastEdit` 需要先停放排版视口、再自己判取景的那一处），
       `store/addPanelEntry.test.ts` 按 TypeScript AST 钉住（追踪改名 / namespace 导入与
       转手再导出，只数真实调用；注释、字符串不算）。
    各入口走哪一层按它**原有**的去重语义定，别为了统一改行为。看护 `store/addToCurrentCanvas.test.ts`
    （别的画布上的图加到本画布 / 带改动 / 来源不动 / 一步撤销 / 再点聚焦 / `openFastEdit` 不变 / 拖放）。
  **新加的图怎么进视野只有一处判：`workspace.frameAddedPanel`**，输入是工作区模式（#706 评审 P2 四条都出在入口分散上）。
  多图排版上：取景「页面 ∪ 这张图」（`fitRectAnimated`）并**留在适应模式**（之后抽屉收起、
  窗口缩放页面仍居中）；拖放到一点、图整张已在视口里就不动视口。单图编辑里（画布上恰好一张）加图 = 第二张进来：
  模式订阅（`startWorkspaceModeSync` → `onLeftSingle`）在切换那一刻取景「页面 ∪ **所有**图」并留在适应模式，
  同一调用栈里的 `frameAddedPanel` 认 `framedBySwitch` 不再取第二遍；画布上的第一张图（0 → 1）由订阅取景那张图本身。
  不再有「进快编停放排版视口、回排版还原」（2026-10-21 删：单图编辑没有回排版这一步，用户说取景「页面 ∪ 图」）。
  `addFigureToLayout` / `openFastEdit` 新建时不 `revealRect`（那会退出适应模式）；只是聚焦 / 打开已有面板时照旧 `revealRect`。
  这块非页面的取景框随画布会话走（`viewportStore.fitFrame()`
  → `canvasSession` 的 `fitFrame`，切回来 `fitRect` 瞬时还原）：会话只记 `fitted` 的话，
  切走再切回按页面重新适配，伸出页面那截被裁掉、之后窗口缩放也只按页面算；取景的就是
  页面时存 null，回来按那时的页面算。

## 2026-10-07 设计刷新（审计 §10.3）：缩略图画的是页面

`CanvasThumb` 的盒子是透明的，**画出来的是页面矩形本身**（纸白 + 1px `border-strong` 发丝线、圆角 4px，内容裁在页面里）：
横版与竖版的缩略图一眼可辨（此前白底与边框画在 svg 盒上，两种页面是同一个白框）。画布列表与版本列表仍共用这一份组件。
画布抽屉：「+」在标题行动作槽、计数在标题旁；行是 `listRowClass` lg（52）、`ui/RowMenu`、F2 改名 / ⌥↑↓ 排序 / 拖动落点线。

## 速查表原要点（2026-10-08 迁入，Windows CRLF 下的 32 KiB 硬线）

`web/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限按 Windows
检出的 CRLF 字节量，#608）。下面是当时写在那一格的要点，原文照搬、一字未改（按「；」分条）；
它们与上文同等有效，改规则时一并改这里。

- 剪贴板主路径是原生 ClipboardEvent
- 默认画布名只有一个生成器
- 缩略图只有一份组件、画的是当前素材
- 类型切换一次 commit 不换 id、`KIND_FIELDS` 编译期完整
- 前后端几何公式同源
- 空态一屏只有一个行动
- 「适应画布」是模式、直接操纵即退出、模式按画布各自记
- 换页面尺寸即重新取景
- 加图软上限缩放、不用阈值，非落点时先避开已有对象排右→下（`placePanelInPage` 的 `occupied`）
- 页面外画淡（`PageOutsideMask`）
- 加图是一条分层链 `addFigureToLayout`（去重 / 聚焦）→ `addPanelToCanvas`（取景，只由 `frameAddedPanel` 判）→ `actions.addPanel`（只改文档，只许 workspace 调），权威在该细则
- **拖页面四条边改画布大小（2026-10-21，渐进式画布改版裁决 5）**：只在多图排版（`mode === 'layout'`）里挂，
  单图编辑没有页面。命中区 `canvas/PageEdgeResize.tsx`（屏幕空间、固定 10 px 宽、只有边没有角、在选框覆盖层之下），
  手势 `canvas/pageEdgeDrag.startPageEdgeResize`。**写文档只有一个食谱** `actions.applyPageSize`（属性栏 `setPageSize`
  与拖边共用，夹取只有一份）；整次拖动一个事务，松手一步撤销，Esc / pointercancel 经 `trackPointer` 的取消出口回到原值
  （含视口平移）。拖左 / 上边 = 页面原点平移：食谱按手势开始时的位置**绝对**写对象与参考线的页面坐标
  （`PageSizeBase`，不累加），视口 `setPan` 同量反向补偿，图在屏幕上不动。吸附与夹取的数学是纯函数
  `lib/pageEdgeResize.resizePageEdge`（宽度离规范栏宽 ±2 mm 吸，⌥ 关；最小 30 mm；0.1 mm 一格）；栏宽读
  `lib/pageColumns.pageColumns`，**与属性栏页面预设同一份**（`CanvasPage.pagePresets` 也经它），不另写第二套数。
  拖动中 `interaction.kind === 'pageedge'`，`pageFit` 的补间取景让位。尺寸标注（`data-page-dims`，`--color-dim`）是画布
  叠加层、只在拖动中挂，不进文档 / 导出 / SVG 预览平面；与对象拖动的对齐吸附（`snapXs`）互不相干。
  尺寸标注与读数（2026-10-22 定稿）：**机械制图式、画在画布里、不进标尺**——页面上方一条横向、左侧一条竖向、两端带箭头的 `--color-dim` 尺寸线（`PageEdgeResize.PageDimensions`，`data-page-dims`）；数字写在**尺寸线中点、线与页面之间**（横线的数字在线下方，竖线的数字转 -90° 在线右侧），离线 3 px，不压线、不断线、**无框无底色**、`type-number`（tabular-nums）；宽、高两条线各写各的数，被拖那一维实心、另一条淡；吸上栏宽时栏宽名小字跟在宽度数字后。几何是纯函数 `canvas/pageEdgeReadout.dimSpan`：页面边超出可视区时线段夹在可视区内、数字居中于可见段中点（线两端对称内缩 4 px，所以线中点 = 可见段中点），被夹那端不画箭头，整段不可见就不画。标尺关着也照常显示（在画布内）。看护 `canvas/pageEdgeReadout.test.ts`、`canvas/pageEdgeResize.test.tsx` 与 `e2e/page-edge-resize.spec.ts`（数字中心 = 尺寸线中点 ±1 px / 在线的页面一侧、离线 2–4 px / 无 border 无背景色 / 不与标尺相交 / 逐帧无额外跳动；变异：给数字加底色、把数字挪出线与页面之间都会红）。
  标注与属性栏画布页头的只读尺寸用会滚的数字（`@sfinterface/numbers`，宪法「只上两处」）：连续拖动 `duration={0}`，
  吸附 / ⌥ 跳变（`pageEdge.rolls`）与属性栏一步到位才滚。
  拖边是对视口的直接操纵：每帧经 `setPan`（停补间、退出「适应画布」，右 / 下边平移量为 0 屏幕上不跳），Esc 取消时恢复原 `fitted`。
  栏宽解析与属性栏预设同一判据 `lib/pageColumns.resolvePageColumns`：跟随全局清单的绑定在 `profileStore.loaded` 之前
  `ready=false`，这一次手势不吸附（每帧现读，目录到了就开始吸）。
  看护：`lib/pageEdgeResize.test.ts`、`canvas/pageEdgeResize.test.tsx`。
- **单图编辑拖画布：边 = 这一维的图幅、⌥ + 边 = 留白、角 = 图幅（ADR 0161，2026-11-02；2026-11-27 修订与排版同一套手势）**：命中区与尺寸标注仍是
  `PageEdgeResize.EdgeStrips` / `EdgeDimensions`（与拖页面边共用），贴在**画布框**上（面板 + 生效留白，`lib/framePad.frameCanvasOf`）；四个角柄 `CornerGrips`
  与选区缩放手柄同画法。**单图编辑里那张图（`activePanelId`）被选中时 `OverlaySvg` 不画它的选区缩放手柄 / 边带**（只留轮廓）：这一层在 `FigureEdgeHandles` 之上，画了就会抢走指针、落到 `startResizeDrag` 的视觉缩放；角 / 边只剩画布框上这一组（精确 manifest 缺席时整组不挂，那时宁可没有手柄）。**边**（`canvas/frameDrag.startFigureEdge`）不按键 = 改被拖那一维的 `figure.size_mm`（`lib/framePad.planFigureEdge`：对边不动、留白 mm 不变，停靠点 起手图幅 / 正方形 / 导出宽 = 栏宽，⌘ 关吸附；提交路径同下面的角）；
  **⌥ + 边** 改 `doc.framePad`（导出 mm，负值 = 裁进图幅）：图不动，整次一个事务一条历史「修改画布留白」；拖动中按 / 松 ⌥ 即时切换，松手那一刻的 ⌥ 算数；
  往里裁的下限 = 让这一维的画布（图幅 + 对边此刻的留白 + 本边）至少剩 5 mm；拖角缩图幅同理（`planFigureCorner`：图幅 + 此刻生效的两侧留白 ≥ 5 mm，等比时宽高取更严的，紧凑边按此刻的内容边缘值算）。
  停靠点 `lib/framePad.planPadEdge`：图边（0）→ 内容边缘（manifest `figure.ink_bbox`，缺席 = 没有这一档）→ 继续往里裁进内容（⌥ 已表示要裁，不另设闸）；左右边还吸「画布宽 = 栏宽」。
  落在紧凑档的边记进 `doc.framePadTight`：图幅再变时按新的内容边缘重算（`effectiveFramePad`，不保留旧 mm）。**角**（`startFigureCornerResize`）= 等比改 `figure.size_mm`
  （⌥ 自由比例且高吸「与宽等长」、⇧ 强制等比、⌘ 关吸附——与排版角柄同一套键；吸附量的是**导出宽 = 图幅 + 左右留白**；对角不动）：拖动中不写文档、只放 `interaction.figureEdgeBox` 预览框，松手 `actions.setFigureFrame` 一次，
  新图回来前 `figureEdgeDrag.holdPlaceholder` 只留虚线框（`figureFramePending`，不随 `end()` 清；撤销 / 当前变体失败 / 20 s 即撤）。两种拖动都写 `interaction.dragStatus`
  （`lib/dragStatus.framePadDragStatus` / `frameEdgeResizeDragStatus` / `frameCornerDragStatus`，框 = 画布框），由拖动状态胶囊 `DragStatusBar` 显示，不随拖动隐藏。画纸 `FastEditPaper` = 画布框；有留白时画布外画淡（`PageOutsideMask rectMm`），取景并进画布框
  （`zoomToSelection.fastEditCanvasBox`）。导出：`singleAnnotatedDocument(…, pad)` 页面 = 图幅 + 留白、图落在 (左, 上)，请求带 `original.pad_mm`，原图口径检查按这个页面判
  （`buildOriginalSpec(…, pad)`）。留白不写回脚本。**权威只认精确 manifest**（`figureFrameFacts`）：缺席 / 被裁 / 旋转 / `size_mm` 只读时整组不挂。
  看护：`lib/framePad.test.ts`、`canvas/frameDrag.test.tsx`、`lib/singleExportDoc.test.ts`、`lib/exportRequest.test.ts`、`e2e/figure-edge-resize.spec.ts`。
- **多图排版里面板的边 = 改图幅（⌥ = 裁剪）、角 = 连图内标注一起缩放（ADR 0161，2026-11-02；2026-11-04 修订去掉开关；2026-11-09 修订往里也改图幅）**：`mode === 'layout'` 下，未旋转 / 未翻转、未锁定面板的四条**边柄**
  走 `canvas/panelEdgeCrop.startPanelHandleDrag`（`OverlaySvg` 的唯一入口；不放进 `startResizeDrag` 是因为它要 `trackPointer`，`interactions` 反向 import 就成环）→ 写 `panel.crop`
  （与裁剪工具同一字段：相对原图幅的 0–1 分数、y 向下；同一条历史标签 `adjustCrop`；整图锚在画布上不动，缩放比不变）。停靠点是纯函数 `lib/panelEdgeCrop.planEdgeDepth`：
  往外到未裁剪（0）为止（**没裁剪过的图从图边继续往外 = 改图幅，见本条末尾**）→ 图边 → **内容边缘**（manifest `gid=="figure"` 的可选 `ink_bbox`，只经 `exactPanelManifest` 读；缺席 = 没有紧凑停靠点也没有闸）→ 越过内容边缘必须按住 ⌥
  （起手就已在内容里的边不设闸）；吸附半径 `snapTolMm`（屏幕 6 px）。旋转 / 翻转面板的边柄、单图编辑的边柄维持原样（边方向要走内容坐标系的反变换，
  与"左 / 右"措辞和 ink 停靠点是两套坐标；这类面板精确裁剪走裁剪工具 `startCropDrag`）。角柄等比缩放时，**整个落在面板可见框里、未锁定未隐藏的标注**（成组须整组都在；判据唯一出处 `lib/annotationScale.annotationsInside`）按同一固定点、同一比例缩放
  位置（框中心）/ 尺寸 / `lib/annotationScale.ANNOTATION_SCALED_FIELDS` 里的页面 pt / mm 量（不按对象类型 switch；每帧从起手快照现算），同一事务一条历史；
  没有开关；同一批标注在拖动 / 方向键移动面板时一起平移（`draggableSelection` → `withFollowers`，历史标签按选中个数）；非等比那一帧（⌥ 反转锁定）标注留在原处。拖动含义由手势每帧写进 `interaction.dragStatus`（`DragStatus {tone, main, detail?, box}`，描述符；构造在 `lib/dragStatus`，`end()` 清；单图编辑复用同一个形状），
  `ContextBar` 里的 `DragStatusBar`（`data-drag-status` / `data-drag-tone`）只读不判，贴在 `box` 下方（放不下贴上方），不受「拖动即藏」影响；没有 dragStatus 时其余手势照旧拖动即藏。字号下限读 `resolveDocumentSpec(...).min_effective_font_size_pt`，
  规范库没载入 / 读不到 = 不判。选中面板不拖时胶囊多「贴合内容」（`actions.fitPanelsToContent`）「取消裁剪」；用不上的那颗不画（缺 ink_bbox / 已贴合 / 没裁过），不留置灰的占位。
  **图边往外 = 改图幅（ADR 0161 修订 2026-11-06）**：`figureFrameFacts` 有值（未裁剪、精确 manifest、`size_mm` 可编辑）时越过吸附半径走纯函数 `planEdgeGrow`：只改被拖那一维，两轴各按自己的缩放比换算（被拉伸过的老面板），缩放比不变所以文字 pt 不变。
  拖动中写 `interaction.figureEdgeBox`，虚线框由 `PageEdgeResize.LayoutFramePreview` 画（只挂在排版；预览与松手后的 `figureFramePending` 占位共用，缺了它 `PanelView` 收起旧图时画布上什么都不剩）；松手先丢裁剪事务再 `setFigureFrame` + `holdPlaceholder`，一条历史。裁剪过 / 不可编辑时停在图边，`cropDragStatus.growBlocked` 说原因。回到未裁剪用 `delete o.crop`：`= undefined` 会给什么都没变的拖动留一条空历史。
  **图边往里也 = 改图幅、⌥ = 裁剪（ADR 0161 修订 2026-11-09）**：`figureFrameFacts` 有值时不按 ⌥ 两个方向都走 `planEdgeGrow`（`outMm` 可负，钳到 `size_mm` 的 min / max），按住 ⌥ 才走 `planEdgeDepth` 裁剪（`alt` 同时放行越过内容边缘）；拖动中按 / 松 ⌥ 即时切换。裁剪过 / 图幅不可编辑的面板边柄照旧只裁剪。
  引擎位图还在路上（取图中 / 挂上了没 `onLoad`，`exactPanelManifest` 为 null）时，拖边与就绪后一样改图幅（#3337）：`size_mm` 的值与上下限不是屏上几何，经 `panelEdgeCrop.frameFactsManifest` 读当前变体的 `exactPanelRender`（不是 `latest` 显示退路）；内容边缘仍只认 `exactPanelManifest`。
  缩小后 `holdPlaceholder` 的 `onSettled` 在新图回来那一刻调 `offerTextFit`：这一维**新增**探出量（`lib/edgeShrinkFit.axisOverflowMm`，逐元素判据就是预检「元素超出图幅」的 `preflight.drawnFigureRect`，同源 `engine/preflight.py::element_overflow`）超过容差 → 通知轨挂一条带按钮的提示
  （`setStatus` + `action`，owner `edge-text-fit:<id>`）；点了走 `actions.setFigureFrameScaled`：页面框不动，按 `planTextFit` 的「刚好放得下」图幅（现在 + 新增探出量，不超过拖之前）出图、整体等比缩进框里，一条历史；估短了新图回来再问一次。提示挂着时撤销 / 改过图幅，按钮什么都不做。
  看护：`lib/panelEdgeCrop.test.ts`、`lib/edgeShrinkFit.test.ts`、`canvas/panelEdgeCrop.test.tsx`、`canvas/layoutCornerFollow.test.tsx`、`canvas/context-bar/dragStatusBar.test.tsx`、`e2e/layout-panel-edge-crop.spec.ts`。
  **拖 / 粘贴文件进画布（ADR 0176）**：舞台 `onDrop` 的系统文件由 `useCanvasScriptDrop` 分派（图片 → `importAndPlace` → `addPanelToCanvas`，不绕过加图分层链；`.py` 的「打开并运行、图放进这张画布」不变）。
  单图编辑里拖进来的图与素材卡拖入一样：不带点、按常规规则摆放并切到多图排版。细则见 `asset-library.md` 末条。
- **引线跟随**（ADR 0208 §六，2026-12-22）：带 `anchor` 的箭头 / 连接线 / 标签跟着目标走，规则在 `lib/anchorFollow`（与 `engine/anchorfollow.py` 严格同源）。
  画在目标里面的形状改尺寸时跟中心、不跟边；箭头、文字和顶在边上的形状跟边。
  只挂在 `documentStore.produceStamped` 一处，拖动、缩放、方向键、属性栏、对齐都经过它，动作里不要另写。手势里每一帧都**从手势起点**算
  （`followGesture`），不按上一帧累加：拖动是按起手快照写绝对位置的，累加会把选区里的引线改歪。
  `overrides: 'restored'` 与 `anchors: 'asWritten'` 的提交原样写（存储里的一整份 / 后端算好的方案）。`annotationsInside` 不带走锚在图外对象上的标注。
  新增复制路径时，`remapLineIds` 旁边同样要调 `remapAnchors`，否则副本会跟着原件跑。看护 `lib/anchorFollow.golden.test.ts`、`store/anchorFollow.test.ts`。
