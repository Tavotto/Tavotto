# ADR 0241：图内文字的背景框默认按字形上下居中

日期：2026-12-14 · 状态：**Accepted**（维护者 2026-12-14 同意方向：「默认按字形居中」；2026-12-15「按推荐推进」——待裁决第 1、2 条已定，第 3 条开关文案在分期 4 给真页面）
编号：0241，已用 `adr-reserve.py` 预留。
相关：[0171](0171-export-edited-script.md)（修改后的 .py 块，`_bbox` 同源对）、[0238](0238-document-forward-compat.md)（文档前向兼容）、
[0028](0028-original-output-spec.md)（画布 = 预览 = 导出）。来信 TVM-R4SA。

## 问题

matplotlib 的文字背景框（`Text.set_bbox` / `FancyBboxPatch`）包的是文字的**排版框**：`[基线 − descent, 基线 + ascent]`，
descent 至少取 `"lp"` 的下沿，mathtext 下标、括号还会更深。大写字母与数字的可见部分只在基线到大写高度之间，于是字形
**整体偏上、框的下半截空着**。几乎所有带框的标注（`Pristine Cu$_2$O(111)  |  $E_f(\mathrm{V_O})$ = 2.40 eV`）都这样。

用户在 Tavotto 里能做的都无效：内边距 `pad` 四边同量增减，行距只影响多行。来信用户只好让 AI 在脚本里写了一个
`BoxStyle.Round` 子类按大写字母中线重摆框——而改一下内边距，旧的 `_boxstyle_set` 又把子类冲成普通 `round`
（这一处已单独修：改 `pad` 时保留原样式类型，PR 见「分期」第 1 条）。

「上下内边距分开设」是用户提的临时方案：每个字号、每段文字都要重新试数，新手做不到。用户要的是「框里的字居中」本身。

## 决定

### 一、居中口径

框按**字形的视觉中线**上下对称，同时仍包住全部墨迹（下标、下沿字母不出框）：

* 西文与数字：中线 = 基线 + ½ 大写高度（量本字体的 `H`）。
* 中日韩文字：中线 = 表意字框（量本字体的 `中` 的墨迹框）的中点——大写高度对中文不成立，套用会让中文偏下。
* 混排：取 `H` 与 `中` 两个墨迹框的并（2026-12-15 实测改定：原稿「按字符数多的一类」在微软雅黑上让中西混排的框偏上 3.7 px——
  汉字在基线下还有一截，只按 `H` 量就漏了它）。
* 多行：上取首行的大写顶（或表意字顶），下取末行基线，中线取两者中点。
* 框高 = 2 × max（中线到排版框上沿，中线到排版框下沿）+ 原 `pad`，即只会**向一侧补高**，不会裁掉任何墨迹。

测量只用公开 API：基线位置用探针 `Text`（转角 0、基线对齐）问 matplotlib 自己的排版框——3.11 起排版框改按字体 OS/2 表定行高，
照旧口径（`"lp"` 的上下沿）自己重算在方正兰亭黑、獅尾宋上偏 4 px；参考字形的墨迹用 `TextToPath.get_text_width_height_descent`。
每次画都现量（之后改文字 / 字号 / 字体的 override 落在哪一步都一样），量不了的（`usetex`、`wrap`、不认识的书写系统、任何异常）退回排版框。

### 二、谁默认打开

| 情形 | 默认 |
| --- | --- |
| 新建项目（本版起）里，脚本自带的 `round` / `square` 背景框 | **按字形居中** |
| 新建项目里，在 Tavotto 里给文字现建的背景框 | **按字形居中** |
| 本版之前保存的项目 | **不变**（保持排版框），属性栏一键切换 |
| 脚本用了自定义框样式（`BoxStyle` 子类、`larrow` / `sawtooth` 等形状） | **不动**——用户已经自己处理过，再补一次就是双重补偿 |

新旧项目靠文档里一个项目级字段区分：`textBoxCentering: "glyph" | "layout"`（项目正文顶层，与其它顶层键同为 camelCase），新建项目写 `"glyph"`；字段缺失或不认识的值 = `"layout"`
（旧项目）。按 ADR 0238，旧版本读到这个未知字段原样保留、不报错。

**到引擎的路**（分期 3 实测后定）：引擎看不见文档，它只认每张图的 override 列表——热态、全量重放、缓存身份、
修改后的 .py 与它的自检都以这份列表为准。所以项目字段由前端展开成每张图一条图级 override
`figure.text_box_centering = "glyph"`（与 ADR 0098 的 `figure.frame` 同一种做法），不另开请求字段：

* 引擎每轮 apply 先撤回上一轮项目默认带上的居中，整轮落定（含图例重建）后再按此刻的图重新带上：图里脚本原样是
  **普通** `round` / `square` 的框（确切类型；在 Tavotto 里现建的框也是），且这一轮没有单个框 `bbox_centering` 的。
  单个框采原样时永远采到脚本原样，撤掉它就回到项目默认——热态 == 全量重放。
* 修改后的 .py：块末尾一句 `_bbox_default(fig)`，同一个判据（块里另记「这个框自己写过居中」）。值是 `layout`、
  或图上没有看得见的底框时这一条不写——新项目里一张没有底框的图，导出的脚本仍是原样。
* **哪些图跟项目默认**（分期 3b，维护者 2026-12-16 选乙）：只有**本来就由引擎画**的图——脚本现画的 runtime 图、带真实修改的图、
  用户点过「用脚本重画」的图。没改过、直接显示脚本自己存的 PDF / 位图原件的图不加（写回过的 PDF 带着与原件一致的基线放上来也算原件，`isJustBakedBaselineOf`）：这条从不成为重画的理由，原件照旧逐像素是
  用户的文件；第一次改它、改由引擎画时一并带上（代价：那一下框里的字会跟着挪约 1 px）。计算图表不加。备选「新项目一律重画」
  不取：每张图都要跑脚本，打开 / 导出变慢、画布不再是原件。
  补 / 撤由 `web/src/lib/textBoxCentering.syncProjectCentering` 在文档每个写入口的收尾统一做（`documentStore` 的
  commit / 事务 / `silent` / `applyDerivedUpdate`），撤销重做按同一条补丁走。它是记号不是修改：「N 项已修改」不数它
  （`overrideCounts`），零编辑判据不把它当真实修改（`artifactValidation.hasRealEdits` ↔ `app._real_edits`）。
  1.0.1 引擎不认识这个 prop：走 `future_props` 跳过、原样留在文件里。用更早版本往 glyph 项目里加的图，下一次提交时补上。
* 零 override 时引擎不碰图：原生对比（Compatibility Guardian 的 `stage_fidelity`、夜跑像素基线）照旧逐像素比原生
  matplotlib，**不需要豁免**（初稿 §五 的「按项目字段跳过背景框 patch」作废）。

### 三、单个框的开关

背景框一节加一个开关「文字上下居中」（override `bbox_centering`，取值 `glyph` / `layout`，缺省跟项目字段）。文案、位置先过
agy 再给维护者看真页面；不撑大现有卡片，塞进背景框已有的那一行。

* 自定义框样式上打开：换成引擎的居中样式（圆角按原样式是不是 `Round` 定，`pad` 不变）；关掉回到脚本原样的样式。
  框样式一律从脚本原样派生（`_SCRIPT_BOXSTYLE`，与分期 1 同一口径），开关来回切热态 == 全量重放。
* 来信用户（旧项目 + 自定义样式）按本稿默认什么都不变：他的 `RoundCapCentered` 在分期 1 之后不再被冲掉，本来就居中；
  想换成 Tavotto 的口径点一下开关。

### 四、实现落点与不变量

* **应用时机**：作为 override 在 `overrides.apply` 里按序应用（与 `bbox_pad` 同档），不在脚本运行时改图——存档快照（save-moment）
  在脚本跑完那一刻拍、只收 matplotlib / numpy 的类（`figcapture.save_moment_module_allowed`），引擎自己的框样式类不能进快照。
  热态 == 全量重放：项目字段在文档里，重放时同样展开成 override。
* **框样式**：引擎一个 `BoxStyle.Round` / `BoxStyle.Square` 的子类，把 `__call__` 收到的 `(y0, height)` 换成对称的版本；
  `pad`、圆角照旧由 `bbox_pad` / `bbox_rounded` 管（`_boxstyle_set` 已保留样式类型）。
* **修改后的 .py（ADR 0171）**：块里带同一个框样式类（ASCII、只用公开 API），每个居中的框写一句 `_bbox(t, "centering", "glyph")`；
  `_bbox` ↔ `overrides` 的同源对拍（`test_block_bbox_matches_the_engine`）加这一项。导出脚本在别处直接跑，框也是居中的。
* **manifest / 命中几何 / 预检**：框是真 patch，manifest 的墨迹框、`interference` 的文字压图判据量到的就是新框，不另立口径。

### 五、对比与看护

* Compatibility Guardian 与「和 matplotlib 原样输出逐像素比」的夜跑：比的是**零 override** 的渲染
  （`scripts/ci/compat_matrix.py::stage_fidelity`），项目默认是一条 override、不在其中，不需要豁免（见「二」）。
* 用例（分期 2 落地的样子）：西文 / 多行 / 公式下标的几何——框中线与大写字母中线差 ≤ 1.1 px（含墨迹取整），墨迹全在框内，
  框只长不缩；阿拉伯文退回原样；PNG（72 / 300 dpi）/ SVG / PDF 真存一次框的挪动量一致（±0.4 pt：3.8 / 3.10 的 SVG
  按自己的量字排排版框，比 Agg 差 0.38 pt）；引擎 ↔ 块画出来的框逐像素对拍，含中文、自定义样式开关、三条任意先后、
  「先画过再改文字」。matplotlib 3.8 / 3.10 / 3.11 各跑一遍。CI 机器上没有中文字体，中文几何不进用例，
  在本机三种中文字体与真 worker 预览（含公式中文混排的分段排）上实测（见「待维护者裁决」第 2 条）。
  旧项目逐像素不变、自定义样式类型不变由分期 3 的项目字段用例看护；每条做撤修复必红的反证。

### 六、要改到的消费点（分期 2–4 逐个核）

* 引擎：`overrides.HANDLERS` / `_BBOX_PROPS` / `BBOX_DEFAULTS`、`_ensure_copy`（图内副本按引用抄底框，取脚本原样）、
  `manifest` 的 bbox 字段（`_boxstyle_info`）。
* 修改后的 .py：`scriptadjust.WRITES` 表态（`test_every_override_key_has_taken_a_side`）、`_RUNTIME` 块与 `_bbox` 对拍。
* 前端：`web/src/lib/textEffects.ts` 的 `bbox_visible` 组、`inspector/presentation/roleProfiles.ts` / `foldSummary.ts`、
  i18n 两份 `inspector.json`。
* 比对：Compatibility Guardian、夜跑像素基线（零 override 比对，不需要豁免，见「二」）。

## 待维护者裁决（2026-12-15 已按推荐定）

1. **「默认」按项目划**（已定）：新建项目居中、旧项目不变，旧项目里重新运行脚本也不变。
2. **中文中线**（已定，实测）：分期 2 在微软雅黑、方正兰亭黑、獅尾宋三种中文字体上量过（纯 matplotlib，加一遍真 worker
   预览路径，含公式与中文混排的分段排）——
   框中线与墨迹中线的差都在 1 px 以内（300 dpi），墨迹全在框内。排版框本来就居中的字体（方正兰亭黑、獅尾宋）框几乎不变，
   微软雅黑与西文字体（Arial、DejaVu）各补高约一个 descent。混排口径按实测改成「两个参考字形的并」（见「一、居中口径」）。
3. 开关文案与位置：分期 4 先过 agy，再给真页面。

## 代价与风险

* 新项目里的带框标注与用户在纯 matplotlib 里 `savefig` 出来的不再逐像素相同（框高最多多出约一个 descent）。导出 .py
  带着居中类，所以「Tavotto 导出的脚本」与 Tavotto 一致；用户**原始**脚本在别处跑仍是 matplotlib 原样。这是有意的差异，
  在发版说明里写一句。
* 框会向一侧长高，排得很挤的图注可能碰到邻近元素——只影响新项目，预检的文字压图检查会提示。
* 字形中线是按字体量的，换字体自动重算；不认识的书写系统（阿拉伯文等）退回排版框，不猜。

## 分期

1. 单独先修（与本 ADR 无关、不等它）：`_boxstyle_set` / 块 `_bbox` 改内边距保留原框样式类型。
2. 引擎框样式类 + `bbox_centering` override + 块写回 + 同源对拍 + 用例（`engine/glyphbox.py`；manifest 行与属性栏在分期 4，
   此前没有入口写这个 override，用户看不到变化）。
3. 项目默认：3a 引擎图级 override `figure.text_box_centering` + 块 `_bbox_default` + 用例（`tests/test_text_box_project_default.py`，
   无入口、用户看不到）；3b 前端项目字段读写与按字段给每张图落 override（新建项目仍不写 `glyph`；范围按上文「哪些图跟项目默认」，看护 `web/src/store/textBoxCentering.test.ts`）。
   **新建项目写 `glyph` 这一处翻转与分期 4 的开关同一个 PR 上**：默认居中要和「能关」一起到用户手里，那个 PR 带发版说明。
   性能（本机 3.11，最小值）：每个居中的框每次绘制约多 0.1–0.6 ms（单行文字只量一次排版框），50 个框约多 4–25 ms。
4. 属性栏开关（agy 审 → 维护者看真页面）：manifest 行 `bbox_centering`（enum `glyph` / `layout`，只给脚本原样确切是 round / square
   的框，自定义样式不给；还没有框时报项目默认，`overrides.centering_row`），前端画成「背景细项」摘要行里的一个开关
   （`presentation/registry` 的 `centering`）；新建项目写 `glyph`（`emptyProject`），读档整份换掉项目字段、旧项目不沿用；
   写回入口只数用户改动（项目默认那条不是可写回的改动）。看护 `tests/test_text_box_project_default.py` 末两条、
   `web/src/components/inspector/textEffects.test.tsx`、`web/src/store/textBoxCentering.test.ts`。
5. 发版后回信 TVM-R4SA。
