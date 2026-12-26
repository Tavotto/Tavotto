# 命中与选择几何

> 原文出自 `web/AGENTS.md`「命中与选择几何」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`web/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`web/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`canvas/arrowNudge.test.tsx`、`canvas/nudgeThenPointer.test.tsx`、`e2e/arrow-nudge.spec.ts`、`canvas/dragCoverage.test.tsx`、`e2e/drag-coverage.spec.ts`、`canvas/patchCarryDrag.test.tsx`、`lib/pathGeom.test.ts`、`elementPathSelection.test.tsx`、`shapeOutline.test.tsx`、`canvas/twinAxesPick.test.tsx`、`e2e/twin-axes-pick.spec.ts`、`canvas/inFigureDrag.test.tsx`、`canvas/axesCompanionDrag.test.tsx`
> `web/AGENTS.md`「必守要点」压缩前原文（2026-10-24，与正文同等有效）：填充按 nonzero、距离换到 mm；描边先于填充（ADR 0086）；⌥ 只换选中且必须说出口；拖动与方向键共用一份 `InFigureMove`（ADR 0093）；拖不动的说出为什么（ADR 0100）

<!-- agents-route
sheet: web/AGENTS.md
order: 190
改到: `lib/pathGeom.ts`、`lib/shapeGeometry.ts`、`pickElement` / `pickElementStack`、⌥ 轮换、`patchContents`、图内拖动吸附 `inFigureSnapCandidates`、随行元素 `companionPatchesFor`、图内平移 `InFigureMove`、方向键微调 `canvas/nudge.ts`
主题: 命中与选择几何 → `hit-and-selection-geometry.md`
必守要点: 填充按 nonzero、距离换到 mm；描边先于填充；⌥ 只换选中且必须说出口；拖动与方向键共用一份 `InFigureMove`
-->

- 图内元素的命中 / 框选 / 描边全在 `web/src/lib/pathGeom.ts`（距离一律换到 mm
  再比，与图内箭头同一口径；填充按 nonzero 缠绕数算内部——判据的完整理由见
  `docs/rules/backend/pdf-backend-boundary.md`，别在别处另写一份 even-odd 的；
  空心只在描边附近命中；无填充且无描边的几何可通过元素表选择；框选是「圈墨迹」不是「戳进去」）；`OverlaySvg` 画
  `<path>` 并套上引擎给的 clip 框。**散点与只有 marker 的 Line2D 也走这一套**
  （2026-09-06）：引擎给每颗 marker 一条闭合子路径（`multi_path`），前端一个字
  没改——几百颗点仍收在**一个** `<path>` 节点里（d 串多几段，DOM 不多一个
  节点，别把它拆成每颗一个元素）；标记数超过 `pathgeom.MAX_MARKERS` 时引擎
  不给 geometry，前端自然退回 bbox 矩形。既有连线又有 marker 的曲线仍只描
  折线（理由在 `src/tavotto/AGENTS.md` 散点几何那段）。**柱形系列也一样**
  （2026-09-13）：引擎给每根柱一条闭合子路径，柱间空白不再命中这组、框选按柱相交、
  选中描的是每根柱。**色条元素的几何代理到它的轴**（`resizable` + `geom_gid = axes_i`，
  与位图 → 宿主子图同一套 `geomTarget`；2026-09-24 起铺满子图的面状色图集合——pcolormesh / contourf 等——也走这一套，引擎侧判据 `manifest._is_area_field`）：点色条就有八个手柄、拖动写的是色条轴的
  `position`，前端一个字没改——看护 `elementPathSelection.test.tsx` 的柱形与色条两组。
  **误差棒 / 茎叶系列、圆 / 椭圆 / 扇形等全部 Patch、带字注释的箭头同样有 geometry**（2026-09-26，
  ADR 0086，引擎侧见 `docs/rules/backend/marker-and-path-geometry.md`），前端一个字没改；真浏览器
  看护 `e2e/element-path-selection.spec.ts` 的误差棒用例（选中轮廓与 SVG 墨迹逐点 < 3px）。
  **命中分层（2026-10-18，ADR 0086 修订，「看得见的墨迹在哪，就选谁」）**：评分不再只看面积。
  引擎在 geometry 上补两项**绘制事实**（`paint_order`、`fill_alpha`，严格同源对见下），
  `pickElementStack` 据此分三层：tier 0 = 描边命中（容差内的曲线 / 空心路径 / **自己画了边线**的填充的
  边线 / 箭头 / 字与图例的框），且没被画在它上面的**不透明**（`fill_alpha ≥ 0.5`，`OPAQUE_FILL_ALPHA`）
  填充盖住；tier 1 = 其余按旧面积评分（仅落在填充内部或外沿容差带、背景类 bbox）；tier 2 = 被上层
  不透明填充盖住的候选，只留给 ⌥ 轮换（排在背景容器之后）。tier 0 内部：先按「离可见墨迹边缘」的
  0.5 mm 档（扣半线宽），再墨迹面积，再 `paint_order` 大者（上层）优先，最后登记序。缺 `paint_order`
  / `fill_alpha`（老 manifest、3D 子轴）一律**不判遮挡**。看护 `canvas/pickStrokeLayers.test.ts`（每条规则
  各一组，逐条变异反证）、`canvas/obliqueProjectionPick.test.ts`（真实用户图夹具）与 `e2e/stroke-over-translucent-fill.spec.ts`（真浏览器 + 真 matplotlib，旧前端上实测红 9/13）。
- **文字 / 图例 / 子图 / 组选择继续用矩形**——它们本来就是矩形语义，别为了统一
  硬转路径。画布**原生**形状同理：`lib/shapeGeometry.ts` 的 `shapeOutline` 是
  ShapeView 显示、透明命中层、覆盖层选中描示**三处唯一的一份轮廓**
  （椭圆/三角/菱形/多边形/大括号；矩形不在此列，直线走端点那套）。
  看护 `pathGeom.test.ts` / `elementPathSelection.test.tsx` / `shapeOutline.test.tsx`。
- **第一下点击让版面挪了的双击（issue #3588）**：1280 以下第一下点中图内元素会换左右栏、重新
  取景，第二下按到的已经是别处（另一个元素或盖上来的属性栏），只改 `onDoubleClick` 接不住。
  `canvas/carriedDoubleClick` 在 window 捕获阶段认第二下：同一处、500ms 内、且取景变了或指针下不再是
  舞台时，整下收掉，松手时做第一下那一点的双击动作；版面没挪一个事件都不拦。属性栏打开不延迟。
  看护：`canvas/carriedDoubleClick.test.tsx`、`e2e/narrow-dblclick.spec.ts`。
- **重叠候选之间的轮换**（2026-09-03，issue #216）：`pickElement` 只回答得了
  「点这儿选谁」，重叠到**评分逐位相同**时给不出第二个答案——twinx 的孪生轴
  与宿主 bbox 一模一样、role 同为 `axes`，先登记的宿主恒胜，twin 容器直选
  点不中，而两个 bbox 之间没有任何空间信号可用。出路是让用户说「换下一个」：
  * **一份有序候选表** `pickElementStack`，`pickElement` 取的就是它的 `[0]`。
    排序 = 分层（上一条）→ 层内评分升序 + **评分相同按 manifest 登记序**（旧实现「严格小于才换
    优胜者」的逐位等价），所以**不轮换时选谁一个字节没变**；评分相同的候选
    因此在表里相邻，宿主的下一个永远是它的孪生轴。别改成靠 `sort` 的稳定性
    兜着——那是隐含依赖，而这里正是重叠次序唯一的出处。
  * **⌥ 点击**在候选间轮换（`cycleOverlapAt`），排在**边框命中区之前**：孪生轴
    与宿主的边框逐位重合，正是最需要轮换的那一点。⌥ 只换选中，不写文档、不
    进历史、不起拖动；⇧ 归加选，两个修饰键各管一件事。
  * **换到了谁必须说出口**：两者的选择框逐像素重合，只换 `selectedGids` 的话
    画布上一个像素都不变，轮换在用户眼里就是「随机换了个选中项」。toast 走
    `status.elementCycled`，措辞用元素树 / 属性页那份 `engineLabel`
    （「子图 2（右轴）」，引擎侧出处 `engine/manifest.py::_twin_axes_labels`），
    **不另造第二套**；`StatusToasts` 自带 `aria-live`。
  * **⌥ 双击不给破例**：两个 pointerdown 已经各轮换一次，`onDoubleClick` 再弹
    快速改字的话，用户要的是「换一个」、拿到的是一次没要的编辑，而且弹层认的是
    `pickElement`（重叠时恒为宿主），与刚换到的不是同一个元素。
  * **键盘等价路径**（issue #37「画布操作要有对象树 / inspector 等价路径」）：
    ⌘K 的 `cycle-overlap` 命令跑同一个动作，没有指针就拿当前选中元素 bbox 的
    中心当那个点（`cycleOverlapSelection`）；几何权威没就位时什么都不动
    （ADR 0017），由调用方说「正在同步」。元素树本来就分得清孪生轴，那是第二
    条键盘入口。**这条路有两个坑，两个都要堵**：① bbox 中心**不一定落在那个
    元素身上**（U 形曲线的中心在杯口里），所以 `cycleElementAt` 收一个 `anchor`
    排在表首（bbox 恒含自己的中心）；② 探针若每次现取就会跟着选中项漂走，
    第三下落进另一组候选，轮换变成出得去回不来的单程票 —— 所以一轮连续轮换里
    探针与 anchor **只取一次**。`cycleProbe` 只认同一次打开、同一面板、同一份已上屏清单和上次轮换写下的选区。
    重开、重画、选了别的又回来都重取，即使 gid 相同。清单还没上屏时指针和键盘都不能轮换。只堵①不堵②的话环会从 3 缩成 2，照样回不去。
  * 看护：`canvas/twinAxesPick.test.tsx`（两个方向各一组：不按 ⌥ 时命中逐条
    不变 / 按 ⌥ 时换得到 twin、说得出是谁、绕得回来）+
    `e2e/twin-axes-pick.spec.ts`（真浏览器 + 真 matplotlib：引擎真的把孪生轴
    发成一个独立 axes 吗、⌥ 真的带得到命中层吗、播报真的看得见吗——jsdom 里
    命中层的 `getBoundingClientRect` 是桩出来的，这几件事量不到）。**它同时进
    webkit 那一腿**：⌥ 唯一没被量到的维度就是「换个引擎还带不带得到 `altKey`」。
- **图内箭头交互**与画布箭头同语义（2026-08-17，elementArrowEditing.test 看护）：
  命中/框选按**线本身**不按 bbox 空白矩形、选中/hover 沿线描示无矩形外框、
  拖端点 shift 锁 15°、整体拖 shift 锁水平/垂直/45°（分数坐标锁角必须换算到
  内容像素系）；图内文字/子图拖动同样有 shift 锁向，画布对象拖动可吸附图内
  元素中心线（elementSnapCandidates）。纯箭头注释（`annotate("", …)`）同样出端点、
  同一套交互（引擎侧见 `docs/rules/backend/axes-and-artist-families.md`）。
- **拖形状带着装在里面的内容走（2026-09-24，用户的流程图：拖框时框里的字与连着框的
  箭头留在原地）**。判据只有 `lib/elementGeom.patchContents` 一处，纯几何、只读权威
  manifest（`exactPanelManifest`）与文档：
  * 文字与形状（`role` 为 `text` / `patch`、可拖）的包围盒（权威 manifest 的；权威在时它与
    文档 overrides 逐字一致，不存在「override 已写、几何未回」要补位移的状态）完全落在容器框里、
    且**面积比容器小**——整体平移；嵌套的框因此带着自己的字走，
    拖外层虚线框 = 搬整个模块。「比容器小」挡的是一样大的两个框（阴影、叠放）互相带着走；
  * 箭头（有 `arrow_endpoints`）按**端点**判：落在框里的那一端跟着走、两端都在则整根
    平移——连着两个框的箭头拖其中一个时被拉长，而不是被扯走；
  * 两条都带 `PATCH_CARRY_TOL_PT`（3pt）容差：annotate 的端点是未扣 shrinkA / shrinkB
    （默认 2pt）的锚点，脚本常把它写在框的名义边上、画出来的圆角框又多一圈 pad；
  * 锁定（`lockedGids`）与隐藏的不动；多选整组拖动时选区里的形状同样带着内容走，已在
    选区里的按选区位移、不重复算。
  每件内容写**它自己的**那条 override（`pos_frac` / `endpoints_frac`，值 = 当前值 + 位移），
  与子图拖动的 `axesCompanions` 同一个办法：文档里仍是普通 override，重放、写回、撤销都
  不需要新机制；连同形状自己进**同一次** `setOverrides`（一条撤销、一次渲染）。预览：
  整体平移的内容平移 SVG 组，只有一端跟随的箭头形状变了、画覆盖层虚线
  （`svgPreviewStore.previewLine`：**挂在预览平面上**，与 SVG 预览同一个账本、同一套收尾——
  松手后留着，权威渲染换上来 / 取消 / 被顶掉时才消失；挂在交互状态上的话 `end()` 一收它就没了，
  慢图上旧箭头会先露出来，#553 评审）。覆盖层上它由 `OverlaySvg` 的 `PreviewLines` 画，**在几何权威
  闸门之外**：松手提交后 overrides 已变、新渲染没回来时 `useExactPanelManifest` 是 null，
  `ElementBoxes` 整个不画，虚线若在里面照样会先消失；换算只用面板与视口，不读 manifest。
  也**不挂在图内编辑态上**：那段时间点一下别的对象 `elementPanelId` 就清掉了，而预览账本
  还在——画哪块面板按 `usePreviewLinePanels`（持有预览线的面板）定。面板被**隐藏 / 删掉**时它的
  PanelView 卸载、`reattachPreview` 再也收不到这份预览，所以 `OverlaySvg` 按文档状态（不挂在某个
  动作上）在 layout effect 里 `discardPanelPreview`：账本整份作废、会话收尾，再显示时从新 SVG 重来。
  **出口是按住 ⌘ / Ctrl = 只拖它自己**——与拖动时临时关吸附同一个修饰键、同一种语义
  （关掉那个聪明的默认行为），⇧ 锁向、⌥ 轮换各有所属；拖动途中随时按下 / 松开都算，
  松手以最后一帧为准。它**推翻**了 #472 时「拖框不带字——要一起走用多选」的约定：
  那条约定下流程图每挪一个框要先圈上框、字、两头的箭头，而箭头还只能整根走。
  看护 `canvas/patchCarryDrag.test.tsx`。
- **图内拖动的吸附**（2026-09-25，用户：拖「Vacuum」吸不到「Superconductor」、轴标题也不吸）：
  图内文字 / 轴标题 / 图例 / 子图的整体拖动与多选整组平移都吸附，候选线唯一出处
  `lib/elementGeom.inFigureSnapCandidates`——别的**可对齐**元素（`isAlignable`，与多选对齐
  同一判据）墨迹框的左中右 / 上中下 + 整图四边与中线，换算到页面 mm 后与画布对象层
  **同一把容差**（`snapTolMm`）、**同一套参考线**（`interactionStore.setSnap`）。
  规则：① 取的是**权威** manifest（旧框会吸到旧位置）；② 被拖元素、它的**后代**与随行
  元素不出线（`interactions.underAny`）——只排除自身不够，子图自己的标题离它的边往往就
  一两个像素，会把一起动的东西吸走（`inFigureDrag.test` 有精确变异）；③ 三线里**离得
  最近**的那条胜出（`geometry.snapMoveNearest`；画布层的 `snapMove` 按顺序取第一条，图内
  元素挨得近，按顺序取会让左边先吸到不相干的线上）；④ ⌘ / Ctrl、吸附总开关、「吸附到
  对象」任一关掉就不吸；shift 锁成水平 / 垂直时只在仍在走的那一轴上吸，锁成 45° 时修正沿锁定
  方向投影（两轴里走得少的那条胜出，另一轴按比例跟着动，#575 评审）；⑤ 面板旋转 / 翻转时
  不吸（与混排对齐同一取舍）；⑥ 吸附只改位移，写法不变（仍是一条 pos_frac / position）。
  ⑦ **吸住后保持（1.75 倍容差放开，ADR 0128 手感裁决 2026-10-15）**：候选线带元信息（`SnapLine`：kind / edge /
  panelId / gid / rect，kind 由 `elementGeom.snapKindOf` 推——轴标题看 gid 后缀 `.xlabel` /
  `.ylabel`，色条看 `is_colorbar`），`snapMoveNearest` X / Y 各自独立，容差内先比档位（`rank`，
  缺省全 0）、同档比距离；手势起手建一份 `SnapHold`（每轴记自身锚点 + 目标线在**本手势候选表**里
  的下标，不记浮点值），这一对距离仍 < 1.75×容差就继续吸它，否则放开重挑，手势结束丢弃；⌘ / Ctrl
  那一帧清空，⇧ 锁向时没被采用的轴也清空。画布对象层 `snapMove` 不动。
  **hold 让位（2026-10-21，用户裁决，ADR 0128 §一修订）**：另一对的距离 < 被保持那对当前距离的 0.25 倍
  （`geometry.SNAP_HOLD_YIELD_RATIO`，档位不更差）时让给它；否则 hold 照旧防抖。等比缩放吸附同比例。
  让位对所有合格对判断（不只看档位优先的总冠军），看护 `scaleSnap.test.ts` 的「所有合格对」一条。
  让位得来的 hold 只在容差内保持（`SnapHold.yielded`，不享受 1.75× 迟滞）；看护 `snapNearest.test.ts` 的「让位得来的 hold」两条、`e2e/cross-figure-align.spec.ts`。
  看护 `lib/snapNearest.test.ts` / `lib/scaleSnap.test.ts` 的让位两条、`e2e/snap-hold-yield-tutorial.spec.ts`。
  ⑧ **跨图对齐同类元素 + 参考线 + 子图缩放手柄吸附（ADR 0128 §二，PR2）**：手势起手把本图候选、
  跨图候选（`elementGeom.crossFigureSnapCandidates`）与参考线合成**一份**数组（hold 按下标认线），
  配对过滤是 `elementGeom.crossFigurePair`：本图线与参考线全收；别的图的线只收 **kind 匹配**且
  **自身边 === 线的边**（色条另可配子图，只配上下边；x / y 轴标题、图标题互不相配）。每种类型只出表里
  那几条边（`CROSS_EDGES`：子图 / 色条 / 图例四边，轴标题 / 图标题中线，普通文字左边与中线）。
  参与的别的图：`type==='panel'`、未隐藏、不是正在编辑的、未旋转 / 翻转、拿得到**权威** manifest
  （ADR 0017）、外框与**视口可见矩形**（`viewportStore.visibleRectMm`，视口尺寸未知时不剔）相交；
  元素中心在它自己面板裁剪窗外的不出线。**邻居要有权威 manifest 才出线，所以进图内编辑时补渲染**：
  `useEngineSync.crossFigureNeighbours`（排版模式、视口里看得见、未隐藏、非 runtime、`cost !== 'heavy'`、
  未旋转 / 翻转、有脚本，且**不是未采用的 PNG 源图**——`isUnadoptedPngSource`：补渲染只能发无 `source_policy` 的 patches=[]，必须先走带策略的采用请求）算出的面板 id 作为 `renderTargets` 的参数传入，「只带基线、没动过」的邻居也渲染一次
  （同 `styleBound` 的纪律；runtime 面板仍不自动执行脚本）；不订阅视口，只在进编辑 / 文档变化时按当时视口算，
  渲染回来后下一次手势起手自然拿到。**只在排版模式**：`workspaceStore.mode === 'fast_edit'`
  不跨图（别的图让开了）；**多选整组平移不跨图**（`InFigureMove.snapKind` 缺省 = 只吸本图与参考线，
  整组没有「同类」可言）。「吸附到参考线」开着时 `doc().guides` 进候选（kind 'guide'，所有自身边都可配）——
  快速编辑里参考线照样画在画布上，所以也吸。**会被钳在图内的路径（子图 / 色条平移 `axesMove.clampedToPanel`、子图缩放手柄）的跨图线与参考线只留落在正在编辑的面板**可见（裁剪后）范围**内的**；图例 / 标题 / 文字提交的是未钳位的锚点，够得着图外的参考线与相邻图的同类元素，不过滤（`crossAndGuideLines(…, clampToPanel)` 由调用方显式传，不按 kind 猜）（页面 mm，x 线在面板可见窗 `[panel.x, panel.x+w]`、y 线在 `[panel.y, panel.y+h]`，含边界——**不是**含被裁掉部分的整图矩形 `panelFullRect`，落在裁掉区域里的线同样够不着；
  `crossAndGuideLines` 末尾过滤）——元素被钳在图内，范围外的线够不着，吸附线与反馈不能指向它；本图候选不动。图内拖动的反馈
  `self` 取**钳位后**实际落下的框（`InFigureMove.settle`，子图被钳在图边时 ≠ 未钳位的 box + 吸附位移；`inFigureSnapper.report` 与
  子图缩放手柄同一做法，等调用方钳位后才发）。`report` 按轴再核一次：最终框上吸上的那条 selfEdge（左中右 / 上中下，页面 mm）与线距离 > 1e-6 mm（被钳位 / 最小尺寸挡住，
  够不着）时，这一轴的吸附线与反馈都不发（`interactions.reached`；位移照常被钳位）。**子图缩放手柄现在吸**（`interactions.axesResizeSnapper`）：
  只吸正在动的那条边（角柄两条）：本图其他子图 / 色条的同一条边、整图四边（不要中线）、别的图子图的
  同一条边、参考线；复用同一把容差、吸住后保持（x / y 各一份 hold）与 ⌘ / Ctrl 临时不吸；吸附只改最终框，
  写法仍是一条 position。**锁比例的子图**（manifest `aspect` 不是 auto：imshow / `set_aspect('equal')` / 数值，`axesLayout.axesAspectLocked`）的手柄**等比缩放**（`axesLayout.lockedAxesResize`：固定点在手柄对侧，边柄另一轴固定左 / 上边，钳在整图里）——自由缩放改了比例，重渲时 `apply_aspect` 会把框缩回原比例并居中，吸到线上的边落不到线上、不动的边也跟着挪（2026-10-28 宣传片测试页实测）；吸附修正相对等比框的边，角柄两轴都吸上取修正小（mm）的那一轴定倍数，线框即结果（看护 `lib/axesLayout.test.ts`、`canvas/crossFigureDrag.test.tsx`「锁比例的子图」）。`set_box_aspect` 定出来的比例 manifest 没报，仍按自由缩放。
  ⑨ **吸附反馈（ADR 0128 §四，PR4）**：`interactionStore.snapFeedback`（`SnapFeedback`：axis / v / self /
  可选 target，页面 mm）与 `snapXs/snapYs` 同一次 `setSnap`（第三参）写、同一次 `end()` 清，值相同不触发；
  构造唯一出处 `lib/snapFeedback.feedbackFor`：`self` = 被拖元素**吸附后**此刻的框（图内拖动；⇧ 锁向没被
  采用的轴不给；子图缩放手柄 = 调用方钳位后的最终框，所以 `axesResizeSnapper.report(rect)` 要等钳位完才发），
  **只框对方**（2026-10-15 裁决：不画自身虚线框，自身只有 `data-snap-self-edge` 加粗 2px 的边，跨度取 `self`）；`target` 仅当胜出线来自**别的面板**且是子图 / 色条 / 图例等元素（带 `rect`，出身不是 frame / figure /
  page / guide / grid）时给对方框。⌘ / Ctrl、旋转面板没有反馈；快速编辑里自身反馈照常显示（本图线、参考线吸上时同样有用），只是没有跨图候选，所以不会有对方框；画布对象平移与非等比缩放、端点拖动
  不给反馈（`setSnap` 不带第三参 = 清空）。绘制在 `OverlaySvg.SnapFeedbackMark`。
  看护：`lib/snapNearest.test.ts`（挑法 / 保持 / 不来回跳 / 类型推断）、
  `canvas/inFigureDrag.test.tsx`「图内拖动：吸住后保持」、`lib/crossFigureSnap.test.ts`（候选出线规则与配对）、
  `canvas/crossFigureDrag.test.tsx`（集成：跨图 / 参考线 / 缩放手柄 / 吸附反馈）、
  `store/interactionStore.test.ts`（反馈生命周期）、`canvas/overlayGrammar.test.tsx`（反馈绘制）、`canvas/snapFeedbackOrder.test.tsx`（反馈画在选中框之上、手柄之下——图内编辑态的反馈在 `ElementBoxes` 里画，主层只画画布对象的）、`e2e/cross-figure-align.spec.ts`
  （功能 `figure.cross-figure-align`）。
- **等比缩放吸附**（ADR 0128 §三）：画布对象锁比例的角柄 / ⇧ 强制等比（含形状）缩放也吸。
  纯函数与候选 / 锚点构造唯一出处 `lib/scaleSnap.ts`，`startResizeDrag` 只接线。
  ① 固定点 F = 被拖手柄对侧、**按 `resizeRect` 实际落位取**（东 / 南向固定左 / 上边，西 / 北向固定
  右 / 下边，没提到的轴固定左 / 上边——边柄等比时 y / x 不动，不是对边中点；`setTxnAnchor` 那份
  只管图幅中途变化的收尾）；② 每个**会动**的锚点 a（相对 F 偏移非零）与候选线 c 解 `s = (c − F) /
  (a − F)`，宽高同乘 s；容差按**锚点此刻位置**（`F + (a − F)·s0`，s0 = 未吸附倍数）到线的距离算，
  容差内先档位后距离，X / Y 合挑一对（只显示胜出那一对的线）；另有**手柄跳变闸门**：这次吸附让框尺寸变化 `|s − s0| × max(w, h)`（≈ 被拖手柄的位移 mm）须 < 0.5×容差（`SCALE_JUMP_FACTOR`，2026-10-15 由 1× 收紧；保持分支 < 0.5×1.75×容差），否则近固定点的锚点会把小误差放大成巨大缩放（锚点距 F 0.1 mm、线距 1 mm → 一下 10 倍）；s 使宽 < 3 或高 < 2 mm 的对不参与；
  ③ 档位：外框↔外框、内容↔内容、任何↔页面 / 参考线 / 网格 = 0，外框↔内容混搭 = 1
  （`scaleTier`）；④ 锚点：外框三线 + 面板（未旋转、未翻转、权威 manifest）子图（`role: axes`
  非色条）与色条各三线，裁剪窗外的线不算；轴标题 / 文字 / 图例不当锚点；⑤ 候选：`candidatesFor`
  那一套（页面 / 别的对象外框 / 参考线 / 网格 / 别的图元素中心线）**加**别的面板（未隐藏、未旋转、
  未翻转、权威 manifest）子图与色条的左右上下边——**只缩放用**（`scaleSnapCandidates`），平移
  候选 `candidatesFor` 对未旋转对象一个字不变（旋转过的标注取 `visualBounds` 外接框的边与中线，ADR 0163）；⑥ 吸住后保持（`ScaleHold`，下标指向手势起手固定的锚点表与候选表，
  跳变 < 0.5×1.75×容差继续吸，⌘ / Ctrl 与非等比的帧清空）；⑦ 旋转过的对象（`rotationDeg`）、文字、Alt 反转成
  非等比的角柄不走这条（后者仍是原来的「只吸正在动的边」）；面板 `rotation` 为 90 / 180 / 270 或翻转时
  只剩外框锚点。吸附只改面板 x / y / w / h，写法不变。
  **开关**：页面线始终参与、参考线 / 网格各看自己的开关（与 `snapCandidates` 一致）；自身子图 / 色条锚点
  （`scaleAnchorsFor` 第三参）与对象类候选归「吸附到对象」，关掉时只剩外框锚点与页面 / 参考线 / 网格候选。
  别的图子图 / 色条的中线以 axes / colorbar 身份出线，与之重合的 `'other'` 线去掉（并列时不让 `'other'` 抢先）。
  ⑧ **反馈**：`ScaleAnchor.rect` 带锚点所属元素在 s=1
  的页面 mm 框（外框锚点 = 起手外框，子图 / 色条锚点 = 那个元素），吸上时 `self = scaledAnchorRect(anchor,
  F, s)`——靠子图锚点是子图框、靠外框锚点是外框；`target` 同图内拖动的规则（别的图的子图 / 色条框）。
  看护：`lib/scaleSnap.test.ts`（挑法 / 档位 / 保持 / 最小尺寸 / 裁剪窗）、
  `canvas/proportionalScaleSnap.test.tsx`（集成 + 平移候选不变 + 吸附反馈的 self / target）、`e2e/proportional-scale-snap.spec.ts`。
- **子图的随行元素跟着一切平移手势走**（2026-09-25，用户：挪过「(a)」再拖主图，标签
  有时不跟）：被手动摆过的后代（带 pos_frac / loc_frac / endpoints_frac）与 manifest
  点名的随行 axes（`follow_gids`：色条、孪生轴），单个子图拖动由 `axesCompanions` 带着走；
  **多选整组平移**以前只写选中的那几条 position——先点主图、⇧ 点色条一起拖正是最自然的
  操作，于是标签「有时跟、有时不跟」。现在整组平移经 `elementGeom.companionPatchesFor`
  补上同一批随行改动（已在选区里的 (gid, prop) 不重复写），预览期色条这类平级 `<g>`
  单独跟手。缩放（单个 / 成组）仍然不带随行元素——该缩到哪里没有可信答案（原有取舍，
  `axesCompanionDrag.test` 钉着）。看护：`canvas/axesCompanionDrag.test.tsx`。
- **真实的组展开成成员（ADR 0102）**：选区里的组（共享色条，`Manifest.groups`）经
  `elementGeom.expandGroups` 展开成成员（子图 + 色条轴），整组平移 / 成组缩放 / 缩放控件全部
  复用多选子图那一套，不另造变换；`resizable: false` 的组不展开。组在画布上点不中，选中组后
  拖任一成员 = 整组平移、只点不拖 = 选中那个成员（`startElementGroupMove` 的 `onTap`）。「任一成员」
  含成员子图里的东西（线、标题、图例、注释）：`elementGeom.entryUnder` 沿真实父级
  （`structuralParent`）找所属成员，不只比 `geomGid(hit)`——否则点到一条线就把选区换成那条线
  （Codex #691）。普通多选仍只认点到的正是选中的那一个。
  **组不能整体变换 = 整组不动**：判据只有 `elementGeom.groupTransformBlocked(panel, manifest, group)`
  一份，回原因——`not_resizable`（成员落位不归 Tavotto 管）、`locked`（成员或共享的色条元素被
  元素树锁住）、`incomplete`（有成员这一版拿不到可写的 position，`alignEntries` 会静默跳过它、剩下的
  照样成组走）。`expandGroups` 用它把这样的组展开为空，拖动、组框手柄（`resolveGroup` 为空就不给）、
  属性页整组缩放、方向键微调（`nudge.moverFor`）同一个出口；要说原因的（拖起来 `explainBlockedGroupDrag`、
  方向键 `announceUnmovable`、组页）用同一判据的 `blockedGroupsIn`，按原因说 `status.groupBlocked.*` /
  组页那一句，只点不拖照常钻进去。不做「跳过不能动的、挪其余的」：共享色条组的意义就是一起动，与画布
  对象组的 `movableTargets` 同一条规则。**新原因只往 `groupTransformBlocked` 里加**（Codex #691 同形状
  出现第二次后收成一处）。
  **不变式：组的变换只有全员刚性与零两种结果**——`expandGroups` 之后的出口不许再逐个过滤成员（方向键
  曾按隐藏过滤、把隐藏成员丢掉）；对齐 / 分布把组当一个单位（`alignUnits`），单位按选区原来的顺序排——
  等宽 / 等高以末位（最后选中的那一个）为基准，组的位置按它或它的成员最先出现处算。看护：`sharedColorbarGroup.test`
  「写下的成员 = expandGroups 的结果」，每个写几何的出口一条。
  **组认领同时点名的成员**（`elementGeom.claimedBySelectedGroups`：成员本身与几何落在成员上的色条 / 位图），
  与组能不能整体变换无关：被挡住的组展开为空，它的成员也不许退回成散选被单独挪走（拖动经
  `expandGroups`、方向键 `moverFor` 同一个判据）；对齐遇到被挡住的组整次不做、按原因说（`group-blocked`）。多宿主
  色条不在任何宿主的 `follow_gids` 里：单拖 B 时 C 与色条都不动。看护：
  `canvas/sharedColorbarGroup.test.tsx`。

- **方向键微调与拖动同一套移动规则**（ADR 0093，2026-09-26，用户：「按上下左右键可以微调位置」——
  实测图内编辑态里选中图例按方向键挪的是整张图，快速编辑里什么都不动）。图内平移的规则只有
  `canvas/interactions.ts` 的 `InFigureMove` 一份（`elementMove` / `arrowMove` / `axesMove` / `groupMove`，
  单个元素走哪一种只在 `inFigureMoveOf` 判）：指针（`trackInFigureMove`，PanelView 按下时经
  `startInFigureDrag`）与键盘（`canvas/nudge.ts`）是它仅有的两个输入端，**别在键盘那边另写一条
  移动逻辑**——随行元素、形状带内容、子图贴边钳位、净位移为零不写（GEO-07）都靠这一份。
  * 图内编辑态（含快速编辑）只推图内选中的元素，没选中时吃掉键、不推面板；锁定 / 隐藏的不动，
    都不能动时说「选中的图内元素不能移动」。画布对象的可移动判据唯一出处 `draggableSelection`。
  * 步长是**页面 mm**：0.5 / ⇧ 5 / ⌥ 0.1，图内按 `panelFullRect`（面板在页面上的实际大小，旋转换回
    内容坐标系）折成分数。**不吸附**——这是与拖动唯一刻意不同的一条（固定步长一吸就离不开参考线）。
  * 一段连续按键 = 一条撤销：方向键全部松开且停顿 `NUDGE_QUIET_MS` 才收尾（「停了」按有没有键按着判，
    连发首延迟会长于阈值）；图内这一段只动预览平面、零渲染，收尾一次 `commit`。微调不占
    `interactionStore.kind`（占了 ⌘Z 会被 `undoRedoBlocked` 挡掉），靠 `registerGesture` 与
    `useKeyboard` 顶部的 `finishNudge` 在离散动作 / 别的键之前落定；系统菜单（加速键可能先于
    keydown 到达）与原生 copy / paste 事件（桌面壳预置「粘贴」直达）一律经 `runDiscreteAction` 闸门：
    焦点在输入框 / 对话框里让位、不收手势，否则先收再执行（看护 `hooks/discreteActionGate.test.tsx`）。
  * 按下指针时这一段在 window 捕获阶段收尾，**同一个事件**随后进命中层 / 选中框手柄时它们闭包里的
    obj / manifest 已经过期：`inFigureBasisStale` 为真（overrides 换了或权威不在画面上）就吞掉这一下
    （读闭包几何的指针处理器——主键按下、右键菜单、双击、选中框手柄——一律经 `guardStale` 包装，清单在它的注释里），
    等这一版的权威挂上再起手——绝不拿旧基线起拖，否则松手会把刚提交的键盘位移盖掉（Codex #671）。
    画布对象的拖动在起手时从 store 现取（`draggableSelection` / `startMoveDrag(objectId)`），不受影响。
  * 几何权威缺席（上一段的渲染还没回来）时不建 `InFigureMove`、不写文档，只记位移，权威挂上画面
    （`displayedExactManifest`）再动；被要求立刻收尾就放弃。
  * 焦点：输入框 / 对话框、控件已 `preventDefault` 的键、ARIA 复合控件（listbox / tree / radiogroup /
    menu / slider …，`useKeyboard.arrowOwnedByWidget`）归它们；`toolbar` 不在此列——画布底部的浮动工具条
    （2026-10-07）自己按 ARIA toolbar 模式认领方向键（`preventDefault`，于是走的是「控件已处理」那一条），
    但鼠标点它**不拿焦点**，点完「选择」接着按方向键照样是微调；标注下拉同理——鼠标打开、选一个形状工具后焦点回到打开前
    那里，不落回触发器（`Menu.pointerKeepsFocus`；键盘打开的照旧回触发器，Codex #833）；选中浮动栏（ContextBar）不做方向键漫游。
  * 选中框手柄（2026-10-07 设计审计 §10.1）：8px 视觉 + 16px 透明命中层（稳定钩子挂在命中层上）+ 沿边的
    命中带（`OverlaySvg.EdgeStrips`，整条边除去两端手柄都能改那一边）；图内元素 / 组框的手柄与命中带一样经
    `guardStale` 包装。看护 `canvas/overlayGrammar.test.tsx`、`canvas/nudgeThenPointer.test.tsx`。
  看护：`canvas/arrowNudge.test.tsx`、`canvas/nudgeThenPointer.test.tsx`、`e2e/arrow-nudge.spec.ts`、`canvas/groupLockDrag.test.ts`。

- **拖不动要说出来（ADR 0100，2026-09-27 拖动全族排查）**：`inFigureMoveOf` 回 null 的元素，
  按下只是选中；**真的拖起来**（过了 `trackPointer` 阈值）才 toast 一句为什么，一次手势只说一次、
  不写项目、不占 `interactionStore.kind`。理由只有 `inFigureImmovableReason` 一处（紧挨着
  `inFigureMoveOf`，只读 manifest 的 role）：数据系列 / 标注箭头 / 图例项 / 刻度 / 3D 轴标题 /
  像素坐标 / 宿主决定落位 / 暂不支持八档，文案 `status.dragNotMovable.*`。方向键微调单选一个
  这样的元素时说同一句（`immovableMessage`），多选或锁定 / 隐藏的仍是「选中的图内元素不能移动」。
  箭头只有 manifest 带 `arrow_of`（属于一段有字的标注）时才说「拖文字」，别的归「暂不支持」。
  **挪过的插图**（manifest `inset_of` + 有 position override）钉在图幅上，拖宿主时由 `axesCompanions`
  带着写同样的位移（SVG 里嵌在宿主 `<g>` 里，不单独预览）；没挪过的由定位器带着走，不多写一条。
  沿 `inset_of` 走完嵌套的插图，连同插图里挪过的后代与插图的随行色条轴。
  看护 `canvas/dragCoverage.test.tsx`、`e2e/drag-coverage.spec.ts`。

- **翻转 / 旋转面板上的图内几何只有一个变换（#832 / #833 评审，2026-10-07）**：PanelView 画这张图是
  `lib/panelTransform` 的 `panelContentTransform`——先在内容空间翻转、再绕中心旋转。叠在图上、或把屏幕位移
  折回内容的每一处都从同一份取，不许只认旋转：覆盖层（`ElementBoxes` / `PreviewLines` 的 `<g transform>`）走
  `canvas/elementGeometry.elementOverlayTransform`（= `panelTransformSvg`）；页面 mm 上的元素框与位移
  （`MeasureChip`、问题标记该接的也是它）走 `elementRectOnPage` / `elementDeltaOnPage`；点选（PanelView `frac`）、
  指针拖动（`contentDelta`）、方向键（`nudge.ts` 的 `toFrac`）走 `pageToContentVec`；画布标注吸图内中心线
  （`elementSnapCandidates`）走 `contentToPageVec`。只认旋转的后果：翻转面板上选中框停在镜像处、点到的是
  镜像处的元素、往右拖 / 按 → 元素在画面上往左走。图内拖动的吸附与混排对齐仍在旋转 / 翻转时整个关掉（上面 ⑤）。
  手柄的**方位**同理：图内元素框的手柄按内容方位摆、整组跟着翻转 / 旋转，光标按它在画面上的方位给
  （`elementGeometry.contentDirOnPage`，翻转面板上内容的东北角画在西北）；裁剪框的手柄按画面方位摆，拖它改的是
  内容里哪条边走 `pageDirInContent`，位移走 `pageToContentVec`，整图锚点与重算包围盒的偏移走 `contentToPageVec`
  ——属性页的换取景 / 重置裁剪（`applyCropDraft`）同一个变换，与 `lib/figureFrame` 一致：完整图在画布上纹丝不动。
  看护 `canvas/flippedElementOverlay.test.tsx`（真 PanelView + OverlaySvg，两份 transform 字符串各自解析比对；含手柄光标、裁剪框）、
  `store/cropFlip.test.ts`、
  `lib/panelTransform.test.ts`、`canvas/measureChip.test.tsx`。

## 速查表原要点（2026-09-25 迁入，#608）

`web/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 填充按 nonzero、距离换到 mm
- 散点 / 柱 / 色条代理几何前端不改
- 矩形语义的继续用矩形
- 重叠候选排序 = 分层（描边 / 填充 / 被盖住）→ 层内评分升序 + 登记序，⌥ 只换选中且必须说出口、探针一轮只取一次
- 拖形状带内容只在 `patchContents` 判、各写各的 override、⌘ / Ctrl 只拖自己
- 图内吸附只认权威框、排除被拖元素的后代与跟着走的内容、就近取线（⌘ / Ctrl 同样临时不吸；图内拖动与缩放手柄一样按「原始位移 + 当下修饰键」重算：停手按 / 松 ⌘ Ctrl 预览即换，提交按松手事件的修饰键，`trackInFigureMove.frame`）
- 整组平移同样带随行元素
