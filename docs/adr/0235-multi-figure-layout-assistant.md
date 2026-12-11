# ADR 0235：多图排版助手——读整张画布、按故事线排版（五期）

日期：2026-12-07 · 状态：**Accepted（维护者 2026-12-07 拍板五期全做、进 1.0；第 1、2 期本轮落地，第 3–5 期按下面的契约接着做）**
**1.0 收敛纪律：新增产品能力。维护者 2026-12-07 给豁免（「别管1.0，我觉得要进1.0」），登记在 `docs/1.0-release-readiness.md` §1.8。**
相关：[0199 一键排版](0199-quick-layout.md)（§十三：Agent 侧的 `order` / `compare` / `emphasis`）、[0206 修改方案卡](0206-change-plan-card.md)
（含 2026-11-30「一键排版不出卡」与 2026-12-04「排版审阅按图拆开」两则修订）、[0212 Agent 矢量编辑工具集](0212-agent-vector-editing-tools.md)、
[0214 建议待办卡](0214-suggestion-todo-card.md)、[0217 插件与桌面的覆盖同步](0217-plugin-desktop-override-sync.md)、
[0219 图的科研关系层](0219-figure-relations.md)（§九：数据本身的含义）、[0223 Agent 绘图 harness](0223-agent-drawing-harness.md)（§四.3 隐私）、
[0198 高级版闭源扩展](0198-closed-source-pro-extension.md)（§三：pro_api 协议）、[0193 高级版授权](0193-paid-edition-license.md)（功能键闭集）、
[0101 排版时间线](0101-layout-timeline.md)（自动检查点）；科学依据 `docs/sciviz/principles.md` P9、`docs/sciviz/decision-framework.md` 第 2 节、G-027、G-058–G-062。

## 问题

改图助手今天只认**一张图**：`AiPanel` 的目标只取单选的脚本面板，选了两张以上或什么都没选，就掉进「选中一张可编辑的图」的空态。
画布上有一组图时，用户最自然的话是「把这几张图排成一个故事」「把结果图放第一个」「这三张要放一起比」，助手没有地方接。

已有的零件各管一段，没有人把它们接起来：

- 一键排版（ADR 0199）是桌面上的一个按钮：按位置认行列、不满行不跨列、没有顺序与主次的概念；§十三 为 Agent 设计了 `order` / `compare` / `emphasis` 三种意图，**只有设计、没有实现**。
- 矢量助手（`vectorscene.build_scene`、`/api/vector-edit/plan`）已经会读整张画布并量子图，但只改文字 / 箭头 / 形状 / 路径，不动图本身，也不动图的位置。
- 排版审阅「交给 Agent 修改」（#2588，ADR 0206 2026-12-04 修订）已经会把一批意见**按图拆开**、一张图一张卡、`BatchGroup` 叠成一摞、`BatchApplyBar`「全部应用」。
- 插件的 `tavotto_layout_*` 只能动矢量对象，没有「图的位置」。

### 维护者 2026-12-07 的拍板（原话，逐字）

> 卡片可以。就分五期做。排版助手直接排。算排法并写入属于高级版，没有授权的用户只能看建议。隐私新句我认可。数据含义给模型。最多8 张。主图跨格要做。现在就开始做，别管1.0，我觉得要进1.0

逐条落成：

1. **卡片可以**：逐图修改用现有的方案卡（每张图一张）；回答 + 可勾选待办用建议待办卡的形态（ADR 0214）。
2. **分五期**：见下面「分期与验收」。
3. **排版助手直接排**：求解后**不出方案卡**，一次 commit、⌘Z 一步撤销、自动检查点（与 2026-11-30「一键排版不出卡」同一口径）。
4. **算排法并写入 = 高级版（`quick-layout` 授权）**，无授权的用户**只给建议**（文字 + 待办），不写文档。
5. **隐私新句认可**（原文见「隐私」一节）。
6. **数据含义给模型**（ADR 0219 §九 的那份，进多图调用；补句待维护者过目，见「隐私」）。
7. **扇出上限 8 张**；**主图跨格要做**（第 5 期）。
8. **进 1.0**，给豁免。

## 决定

### 一、目标模型：`panel | canvas`

助手的目标从「一个面板」扩为两种。判据是**一个纯函数**（`web/src/lib/layoutArrange.ts`，与 `assistantPlanRoute.ts` 同一种写法，不在组件里散落），优先级自上而下：

| 条件 | 目标 |
| --- | --- |
| 图内编辑中（`elementPanelId`），或选中恰好一张**可编辑的图**（有脚本） | `panel`（照旧，本 ADR 不动） |
| 选区里有矢量对象（文字 / 箭头 / 形状 / 路径） | 矢量助手（照旧，ADR 0212；与「选中 ≥2 张图」同时成立时矢量对象优先，因为用户点名了它们） |
| 选中 **≥2 张可编辑的图** | `canvas`，范围 = 所选的这几张 |
| 没选中任何图 / 矢量对象，且画布上有 **≥2 张可编辑的图** | `canvas`，范围 = 全部可编辑的图 |
| 只有一张可编辑的图、什么都没选 | `panel`（单图编辑，照旧回落） |
| 其余（0 张、内嵌画布 / playground、开关 `ai.change_plan.enabled` 关着） | 空态（`NoPanelState`，只是多了整张画布的入口，见下） |

- 「可编辑的图」= 画布上不隐藏、有脚本来源、非位图、非来源驱动 artifact 的面板（与 `assistantUsesPlan` 的第 5 条同一口径）；其余的图（位图、冻结图、没脚本的素材）**不进范围、不会被点名**，但它们仍在摘要里作为占位（只有外框），让模型知道版面上有它们。
- 附了参考图的输入（矢量助手的参考图复刻）不走 `canvas`；`canvas` 目标不接附件。
- `NoPanelState` 保留「按名字点选单张图」，另加整张画布的入口：**塞进已有的那一行里**，只一句书面语（不加说明段落、不撑大空态；ADR 0206 2026-11-30 起的「新控件不撑大卡片」纪律）。

### 二、画布级结构化调用与三类输出

新端点（**只算不写**，`/api/layout-arrange/plan`，形状与 `/api/vector-edit/plan` 一致）：

- `POST`：`{canvas, instruction, scope, standard?, grid?, previous?, connection?, model?, effort?, locale?, client_request_id}` → 202 `{plan_id, state: "running", phase}`；
  `GET /api/layout-arrange/plan/<plan_id>` 轮询：`running` / `failed`（稳定码，沿用 `change_plan_*`，不新增码）/ `ready`（方案）。结果只放进程内存（`vectorplan.keep_result`），**不写盘**。
- `canvas` 是前端给的内存画布（后端读不到桌面内存里的文档）：**整张画布的全部子图外框 + `scope`（要排 / 要改的子图 id）**；矢量对象一律不带，文字只带「(a)」形的序号标签（位置 + 标签文字，隐私句已覆盖；其余画布文字不在隐私句覆盖之内），后端收到别的也丢掉。
- 模型调用复用 `changeplan._structured`（kind `figure_edit`，与改图助手同档上限；同一条连接解析、同一组稳定码、不新增执行器工具、**不新增调用 `ai_structured` 的模块**——入口 `changeplan.ask_layout_arrange` 与 `ask_vector_edits` 并列）。
- 同一画布同一时刻一个任务（`changeplan.begin` 的互斥键 `__layout_arrange__`）；请求幂等沿用 `client_request_id`。

模型一次答一份 JSON，**三类输出互相独立、都可为空**：

```text
{
  "intent":  "question" | "arrange" | "edit",        // 对这句话的分类（同 ADR 0214 §一）
  "reply":   "回答 / 排版建议（文字）",                 // question 与 arrange 都用；≤ 1200 字
  "choices": [{"question": "…", "options": ["…", …]}], // 目的不明时的选择题（≤ 1 道、2–4 个选项）；有选择题时其余输出可为空
  "todos":   [{"label", "why?", "kind": "layout" | "figure", "ref?", "instruction?"}],  // ≤ 12 条
  "layout_intent": {"order", "compare", "emphasis", "rationale"} | null,                // 见「五、意图」；arrange 才有
  "edits":   [{"ref", "instruction"}],                // 逐图修改；每张图至多一条
  "unhandled": [{"reason"}]
}
```

- **提问（question）**：回答 + 可勾选待办。待办 `kind: "figure"` 带 `ref` 与可直接发给该图的 `instruction`（点「改这 N 项」才扇出）；`kind: "layout"` 是版面层面的（顺序、对齐、主次），**本期只列出来、不可勾选执行**（第 3 期起由「直接排」承接）。
- **排版建议（arrange）**：第 1、2 期只给建议文字（`reply`）与 `layout_intent`（只存、不落地）；第 3 期起有授权就直接排。
- **逐图修改（edit）**：扇出（见下）。
- 输出体积与条数有上限、逐条不合格的丢那一条、整份不合格才失败（`change_plan_model_failed`）；`ref` 必须在 `scope` 内，范围外的引用整条丢弃并记进 `unhandled`。

### 三、逐图修改扇出（第 1 期）

- 每条 `edit` 扇成**一份现有的单图方案请求**（`POST /api/change-plans`，`source: "assistant"`，`instruction` = 这条的 `instruction`），一张图一张卡；各份共用一个批次号（`request.batch`），因此直接复用 #2588 的 `planShownFor`、`BatchGroup`（≥3 张叠起来）、`BatchApplyBar`（「全部应用」）与 `layoutReviewBatches` 的分派口径（同一个图文件放了两块面板：后到的落成失败卡 +「重试」）。
- **上限 8 张**（维护者 2026-12-07）：超出的不出卡，卡下一句书面语提示「还有 N 张图未处理，可分批说明」；上限常量唯一出处后端 `layoutarrange.MAX_FAN_OUT = 8`、前端读回包 `over_limit`，不抄第二份。
- 扇出出来的卡是助手来源：**不触发「整条交给改脚本」的自动续走**——单图方案若判定「整条都要改脚本」（`allNeedScript` / `allOutOfScope`），批里的卡只落成「交给改脚本」的一行灰字，由用户逐张点，**绝不自动起最多 8 个脚本 Agent**。
- 画布级的回答与待办不属于某张图，画在一张轻量的「画布回合」里（用户气泡 + 助手正文 + 待办 + 选择题），不进 `PlanEntry` 家族。

### 四、画布摘要（`layoutdigest`，第 2 期）

模型看不到图（Tavotto Agent 背后的 DeepSeek 等不收图），所以**摘要必须文字够用**。`engine/layoutdigest.py` 是一个**纯函数**：输入画布 dict、已量过的子图（`vectorscene.build_scene` 的输入）与数据含义的查表函数，输出摘要；
桌面端点（内存画布）、插件工具（磁盘排版）与离线评测（不起 worker）共用它。

```text
{
  "page":  {"w_mm", "h_mm", "margin_mm?", "column_mm?": {"single?", "double?"}, "gap_mm?"},   // gap = 相邻图外框间距的中位数
  "grid":  {"rows", "cols"} | null,                       // 一键排版的网格记忆，只在仍有效时
  "figures": [{
     "ref": "P1", "file": "项目相对文件名",
     "box_mm": [x, y, w, h], "size_mm": [w, h],           // 画布上的落位与大小
     "rotated?": 90, "raster?": true, "frozen?": true, "in_scope": true,
     "cell?": [row, col],                                  // 网格记忆里的格子
     "kind?": "line" | "scatter" | "bar" | "box" | "heatmap" | "image" | "mixed",   // 图型归纳（只从元素角色归纳，不读脚本）
     "axes?": [{"x_title?", "y_title?", "xlim?", "ylim?", "xscale?", "yscale?"}],    // 轴数、标题、范围、刻度类型
     "series?": ["≤ 8 个 × ≤ 30 字的系列名"], "legend?": true, "colorbar?": true,
     "same_as_prev?": {"x_title", "y_title", "xlim", "ylim", "series"},              // 与上一张是否一致（布尔事实，不给值）
     "meaning?": [...],                                    // 数据含义（ADR 0219 §九）：只给应用内助手（插件工具不带）
     "measured": true | false, "unmeasured?": "原因码"
  }],
  "elided": 0                                              // 超过 12 张时，后面的图只给 ref / 外框 / 轴标题 / 序号
}
```

- 体积：每图约 600–900 字符；**≤ 12 张全量，超出的只给外框、轴标题与序号**；整份摘要有字数上限，超了先省 `series` 再省 `same_as_prev`。量不了的图（冻结、位图、没脚本、超时）只有外框，`measured: false` + 原因码，**如实写出来、不假装**。
- 角色白名单：只收 `axis_label`、`title`（轴 / 图标题）、`legend` 条目、系列名（`line` / `scatter` / `bar*` / `errorbar`…的 label）；**刻度文字、自由文本、批注不进摘要**（隐私句没列）。范围数值只来自坐标轴 `xlim` / `ylim`；**数据值、脚本、脚本路径、项目文件不进摘要**。
- 量的预算沿用 `_vector_measure_for`（每图 20 s、总共 60 s，超了退外框）：大画布会有一部分图没量到，摘要照实标，模型据此保守。
- 摘要里**没有**显示名（`name`）和画布上的文字（现有的 (a)(b) 标签、批注）：隐私句只列了「位置、大小、项目相对文件名」。想要「已有序号」要先改隐私句，见「隐私」。

### 五、意图结构与核对规则（`layoutintent`）

沿用 ADR 0199 §十三 的三种意图，加一句必填的理由：

```text
{
  "order":     ["P2", "P1", "P3"],        // 叙事顺序：范围内每张图恰好一次；决定阅读顺序与 (a)(b)(c)
  "compare":   [["P1", "P2"], ["P3", "P4"]],  // 若干组「要互相比较」的图：每组 ≥ 2 张，组间不相交；同组放同一行或同一列、轴线对齐
  "emphasis":  "P3" | null,                // 主结果；至多一张；可跨格（第 5 期：最多 2 × 2 格，且不超过整版面积一半）
  "rationale": "一句话"                     // 必填；为什么这样排（科学依据 / 用户的话）；≤ 200 字
}
```

- **只给意图、不给坐标**：模型不写毫米，求解器落实。`order` 缺省 = 按摆放位置；`compare` / `emphasis` 缺省 = 没有。
- **核对（开源侧，`engine/layoutintent.py`，纯函数）**：引用必须在 `scope` 里；`order` 每张图恰一次；`compare` 各组 ≥ 2 张且不相交；`emphasis` 在范围内且最多一张；`rationale` 非空；形状不对。
  **任一条不过，整份意图丢弃**，退回「按位置排」，并给一句说明的原因码（闭集：`intent_bad_shape` / `intent_unknown_ref` / `intent_order_incomplete` / `intent_compare_invalid` / `intent_emphasis_invalid` / `intent_no_rationale`）。不部分采纳——部分采纳的意图和用户读到的 `rationale` 对不上。
- 同一 `compare` 组的 y 范围不一致：只按 V-006 提示，**不替用户改数据范围**（P3、P4）。
- **目的不明出选择题，不自己猜**（**2026-12-09 修订（二）：只说「排一下」不再问，直接按位置顺序排、不设主图；明确说了比较 / 主次而判断不了才问**；P9「谁来定意图」、`decision-framework.md` 第 2 节）：用户只说「排一下」而轴标题、图型也看不出谁与谁比较 / 谁是主结果时，`choices` 出一道选择题（选项含「按位置顺序排就好」），`layout_intent` 为空；用户点一个选项后再发一次请求（原话 + 选项）。
- 用户或期刊已指定顺序 / 版式：照做（P9 不适用条款）。

### 六、求解：档 1 摆位翻译与档 2 sidecar 协议（第 3、5 期）

闭源求解器（`tavotto-pro` 的 `quicklayout.py`）今天**按位置认行列**（`_infer_cells`），没有 `order` / `groups` / `span`；本 ADR 分两档接上，**旧组件永远能用档 1**：

- **档 1（第 3 期，开源侧，不改组件）**：`layoutintent` 把意图翻译成一份**目标骨架**——行列数、每张图落在哪个格子（`order` 决定阅读顺序、`compare` 同组同行 / 同列、`emphasis` 暂不跨格）——再把每张图的外框**挪到该格子的位置**（合成画布，只用于喂求解器），调现有的 `quicklayout.plan(columns)` 求解；求解结果才是写入文档的几何。
  合成画布的取值要有**逐例验证**（评测集覆盖 2/3/4/6/8 张、不满行、横竖混排），求解器认错行列时退回「按位置排」并说明；不得为了「像」去手写毫米。
- **档 2（第 5 期，改闭源组件）**：`pro_api` 请求加三个**可选**字段——`order: [ref]`、`groups: [[ref]]`、`span: {ref: [行数, 列数]}`，只给 `ref` 与数字，不给轴标题等文字；协议次版本 +1，组件在握手时自报能力集；
  能力集里没有 `layout_intent` 的旧组件**忽略这三个字段**，开源侧退回档 1（前端文案不为此多出一句）。主图跨格：`span` 最多 2 × 2 且不超过整版面积的一半（ADR 0199 §十三）。第 5 期由另一位做，改 `tavotto-pro` 与 `docs/rules/` 的 pro_api 协议一节。

### 七、高级版边界

- **求解 + 写入 = 高级版**，功能键就是已有的 `quick-layout`（`license.py` 的功能键闭集不新增）；`license.has` 仍只在 ADR 0199 §九 登记的位置判断，**MCP 层不新增权益判断**——插件侧写入工具无授权回结构化 `pro_required`（沿用 0199 §十三「免费用户的工具列表里也有」）。
- **无授权 = 只给建议**：回答、`reply` 里的排版建议、待办（`layout` 类只列不做）、逐图修改的卡**全部免费**（逐图修改是现有的单图方案卡，本来就免费）。
- 第 1、2 期只有建议与逐图卡，**不做任何授权判断**；`tavotto_layout_story`（第 2 期插件工具）是只读、免费。

### 八、「直接排」（第 3 期）

有授权时：模型意图 → 核对 → 档 1/2 求解 → 「图还是出发时那样」核对 → **一次 commit**（一次排版一条历史）、⌘Z 一步撤回、自动检查点（ADR 0101）、「已排好 · 撤销」胶囊——与 2026-11-30 一键排版同一套，**不出方案卡、不出预览出图**。排完后一句书面语交代：按什么顺序、哪几张放一起、谁是主图、理由（`rationale`）。

### 第 3 期实施记录（2026-12-07）

- 宿主 `SUPPORTED_PRO_API = {1, 2}`（`proinstall`），`prohost` 记下握手的 `pro_api` 并以 `prohost.pro_api(feature)` 暴露；组件回 ≥ 2 才带 `order` / `groups` / `span`（档 2），否则一个新字段都不发（档 1：`layoutintent.tier1` 把每张图的外框改写成目标骨架，再按位置排）。
- `/api/pro/quick-layout/plan` 多一个可选 `intent`（面板用 key = 画布对象 id）；回包多 `intent: {applied, tier, reason?, dropped?}`，`grid.spans` 多一个可选的 `{图: [行数, 列数]}`。意图核对不过（含范围外的 key）整份忽略，`tier` 记 0。
- 档 1 不做主图跨格（`dropped: ["emphasis"]`）、放不下的比较组放弃分组（`dropped: ["compare"]`），界面各用一句话说明；组件回 `applied: false` 或旧的 `pro_api` 2 组件不认意图（`pro_outdated`）同样一句话。带跨格的网格不留网格记忆（分隔线与「拖分隔线重排」还不认跨格），这一轮结果照常落地。
- 前端 `runQuickLayoutArrange(scope, intent)` = 一键排版同一条链路（一次 commit、自动检查点、「已排好 · 撤销」胶囊）；没有 `quick-layout` 授权时不发请求，回合只留建议。
- **未做**：排完后一句交代顺序 / 理由（`rationale` 目前只在回答文字里）、整张画布图片（读图）——留给下一轮，见交回的待办。

### 第 4 期实施记录（2026-12-08）

- 插件工具 `tavotto_layout_arrange_plan`（只算不写，回复述 `echo` 与 `echo_digest`）/ `tavotto_layout_arrange_apply`（带回 `intent`、`base_revision`、`echo_digest` 才写，回 `undo_token`，撤销就是 `tavotto_layout_annotate_undo`）。没有 `quick-layout` 授权在求解之前就回结构化 `pro_required`（不是错误、不起 worker、一个字不写）；意图先经 `layoutintent.check`，不合规整份不用（`bad_intent`）。
- 引擎 `layoutarrangeapply`：意图（短号 → 对象 id）随请求交给一键排版的同一个 `quicklayout.plan`（档 1 / 档 2 由组件版本决定）；`apply_plan_to_canvas` 与前端 `applyPlanToDoc` 是**严格同源对**，共用黄金向量 `tests/golden/layout_arrange_apply_vectors.json`（已登记 `docs/rules/repo/same-origin-pairs.md`）。写入走 `layoutannotate.write_canvas`（同一把文档锁、修订号闸、撤销留存）。
- 与桌面的差别（有意）：插件写的是单张画布，所以不注销 `style.owned`、不写网格记忆（都在画布之外，桌面打开后按位置自行核对）；固定 `canvas: keep`、`fix_spec: false`（只排版，不顺手改字体字号）；页面只在放不下时才变，**变了桌面就不能三方合并**（画布其余键必须不变），那时回到另存 / 覆盖的老路。
- 桌面开着同一份排版：`agent_additions` 把这次写入当一次 Agent 写入报出（图的位置 / 尺寸 / 覆盖是 `changed`，新标签是 `added`），前端 `agentMerge` 按字段三方合并，桌面碰过位置的那张图整份不并。
- 工具描述预算没动（9000），细则在 `references/layout-annotate.md`；遥测走 `other` 桶，不升同意版本。
- **未做**：真组件联调（授权后的求解 / 写入 / 撤销只用桩验证，真 stdio 测试覆盖列表、无授权与用法错误）；tavotto-pro 的 `golden_quicklayout.json` 在私有仓库，本仓库没有拷贝，黄金向量是自己造的；整张画布读图。

### 2026-12-09 修订：主图的大小与方位照用户的话落实，版面描述按求解结果写（用户选方案 A）

**起因（联调）**：在改图助手里说「把 Fig1 当主图，占两行两列，其余放右边」（3 张图），实际 Fig1 横跨上面一整行（`spans=[1,2]`）、另两张并排在下面，
助手却回复「主图放大置于左侧，P2 与 P3 依次叠放在右侧」。三处根因：意图只有 `emphasis`、不带大小与方位；`layoutintent.sidecar_fields`
把跨格写死（≤ 6 张 1 × 2，更多 2 × 2）；回复的版面描述是模型事先自己写的。**用户 2026-12-09 选方案 A，进 1.0**（沿用本 ADR 的 1.0 豁免）。

1. **意图加两个可选字段**：`span: [行数, 列数]`（用户说了主图占几行几列才给）、`placement`（主图贴着哪一边，闭集 `left` / `top` / `right` / `bottom`）。
   两者都要有 `emphasis`，否则 `intent_emphasis_invalid`；形状不对 `intent_bad_shape`（**不新增原因码**）。没说 = 不出这两个键，沿用原来的自动规则。
   大小的上限仍由组件判（≤ 2 × 2、不超过整版一半），超了组件回 `span_too_big` / `no_fit`，整份退回按位置排，界面用现有的「主图放不下跨格，已按普通网格排好」。
2. **组件（tavotto-pro）**：`span` 可再带 `side`。给了 side 时主图占满那一边的整段（左 / 右：网格行数 = 主图行数；上 / 下：网格列数 = 主图列数），
   其余各图按 `order` 行优先填进另一侧，只在那块区域最后一行的行尾留空；序号仍按 `order` 编，不按位置重排。不带 side 的请求输出逐字节不变（组件仓库
   新增 132 个带意图请求的输出存档）。另一侧按最小尺寸放不下「不超过整版一半」时把它加宽 / 加高（每张图至多独占一列 / 一行），仍超才
   `span_too_big`：自动规则给的跨格（3 张图、主图 2 × 2 贴左）排成 2 × 4，其余两张在主图右边第一行、右下两格空（2 × 3 竖叠时主图占
   4 / 6 格，超过一半）；2 张图、主图 2 × 2 仍是 `span_too_big`。
   **用户 2026-12-09 裁决（选 A）**：只有用户在意图里明确给了 `span` 时，上限放宽到「不超过整版三分之二」（宿主在组件报 `layout_placement`
   时给 `span` 标 `explicit: true`，组件三处同一校验都改走 `_too_big`）；自动规则给的跨格仍按一半。于是联调那句话（3 张图、主图 2 × 2 贴左）
   排成 2 × 3：主图在左、另两张在右侧上下叠放，没有空格。主图最多 2 × 2 的硬上限不变：有其余图时 2 × 2 至多占 4 / 6 格，三分之二在实际请求里
   只会由超过 2 × 2 的大小触发（同样回 `span_too_big`）。
   **宿主验收顺带修正**：`quicklayout.check` 原来按图框上沿分组比下沿，跨两行的主图与第一行的图同组、下沿必差一整行，凡跨行的主图一律
   `not_converged`（组件 #14 起的 2 × 2 / 2 × 1 跨格实际从没排成过，联调只见到 1 × 2）。改为上沿按上沿分组、下沿按下沿分组；普通网格同一行
   图框等高，分组与原来相同。实跑（真 worker 渲 `examples/figures` 三张图 + 组件 dev 通道）2 × 2 左、2 × 1 右、1 × 2 上 / 下都过验收。
3. **协商：`pro_api` 不升，用 hello 的 `caps`**。组件握手多报 `caps: ["layout_placement"]`；宿主（`prohost.caps`）只在列了才发 `span.side`。
   核实过：`pro_api` 2 的旧组件（测试通道 1.0.1-t1）对 `span` 里多出的键**静默忽略、不报错**，所以不能靠「发了看回包」；升 `pro_api` 3 则要另发一份组件
   给只认 {1, 2} 的旧宿主（清单按宿主支持的 `pro_api` 选组件）。旧组件：不发 side，`intent.dropped` 记 `placement`，界面沿用「主图跨格需要更新高级版组件，
   已按顺序排好」那一句；`pro_api` 1 的组件走档 1，照旧略去主图（`dropped: ["emphasis"]`）。
4. **版面描述按求解结果**：`quicklayout.plan` 回包 `intent.layout = {rows, cols, main?: {key, span, side}}`，由 `layoutintent.describe` 从求解结果的
   `grid` 算出（主图实际贴着的一边，哪边都不贴 = 不说方位）；要的方位在结果里没落实同样记 `dropped: ["placement"]`。
   - 应用内：「直接排」落地后在画布回合的回答下面加一句「实际版面为 r 行 c 列，主图（图 x）占 a 行 b 列，位于左侧。」（主图用此刻的序号字母）；
     提示词要求模型的 `reply` 不写位置、所在的边、行列数与大小，也不说已经排好。模型的 `reply` 仍保留（讲先后、比较与理由）。
   - 插件：`tavotto_layout_arrange_plan` / `apply` 的复述第一行是「实际版面：…」，工具结果提示 Agent 只转述这一行；schema 收 `span` / `placement`。
5. 同源对 `applyPlanToDoc` ↔ `apply_plan_to_canvas` 未改（落位规则不变），黄金向量不动。

### 2026-12-09 修订（二）：只说「一键排版」直接排；每一轮都说清结果（12-09 用户拍板）

**起因（beta 上手）**：用户在改图助手里说「一键排版」，5 次里有 3 次没排成、回复里也没说原因。主因是上面第五节「目的不明出选择题，不自己猜」：
只说「一键排版」时模型出了 `choices`，而 `validate` 在有选择题时不收 `layout_intent`，于是前端什么也没排；另有判成提问 / 修改、意图不合规（`intent_dropped`）、结果过期几条同样静默的分支。

**12-09 用户拍板**（推翻「目的不明就问」的旧决定，仅限这一种情形）：

1. 用户只说「一键排版 / 排一下」，没有交代比较的目的或主次时，**直接排**：给 `layout_intent`（`order` / `compare` 留空、`emphasis` 为 `null`，按当前位置顺序排，不设主图），
   效果等同于点那个按钮。只有用户**明确说了**比较或主次的目的、而摘要又确实判断不了时，才出选择题（选项仍含「按现在的位置顺序排就好」）。
   `validate`：选择题与合规的 `layout_intent` 同时出现时以意图为准、丢掉选择题；意图缺失或不合规时选择题照留。**什么都没要求的空意图（order / compare 空、无主图、无大小与方位）归一成「没有意图」**，由前端不带意图按当前位置排：带着空 `order` 走档 1 会被换回文档顺序，用户手动挪过图后再说「排一下」会被恢复成插入时的顺序。
2. **每一轮都说清结果**：回合里有一句书面语，分情况说明已排好（沿用「实际版面为 …」，不重复）或没排的原因——出了选择题、判成了修改、没有授权、
   另一次排版进行中、没排成、版面在等待期间已变；排了但各图位置与大小与原来相同也说一句。真正的提问回合不另说。句子只按**程序已知的事实**写，不经模型。
   **意图缺失或不合规（`intent_dropped`）、短号不认识时不再提示，改为不带意图按当前位置排**——这样做回到了原设计「退回按位置排」（上文第五节 / 分期表第 3 期）。
3. 本地日志（`layout-arrange`）每回合记一行枚举值：`intent`、`has_choices`、`layout_intent`、`intent_dropped`；不记用户的话与模型的回答。
4. 第五节「目的不明出选择题」一条按本修订理解；其余（主次由作者定、不自己猜主图）不变——不明确说主次就**不设主图**，而不是猜一个。

### 九、数据含义

维护者 2026-12-07「数据含义给模型」：多图调用带上 ADR 0219 §九 的那份数据含义（变量名、单位、点数、是否经脚本缩放），作为每张图 `meaning`。**出口仍只有这一个**：

- 只进「应用内多图调用」，经**一个开关**控制（与单图助手的数据含义同一个口径：关着一字不发）；
- **不进插件工具 `tavotto_layout_story`**（0219 §九「不进插件宿主 Agent 的读图工具」仍然有效）、不进诊断包、不进审阅分享；
- 隐私句里的补句**待维护者过目后才接进代码**（见下）；补句已于 2026-12-07 获维护者批准、逐字并进第一句（见「隐私」），`meaning` 接入点已打开。

### 十、隐私

**逐字原文（维护者 2026-12-07 认可，逐字进 `docs/privacy.md`「Change plans in the assistant」，不改一个字）**：

> * **Arranging several figures.** When you ask the assistant to arrange or reorder the figures on a canvas, the plan request carries, for each figure involved, its position and size on the canvas, its project-relative file name, and a short description worked out on your computer from how it is drawn: the chart type, the axis titles and ranges, the curve and legend names, whether it has a legend or a colour bar, and any panel label it already carries. It also carries the page size, the journal column width and your instruction. The figures' data values, scripts and project files are not sent. The plan request also carries, for each figure, a short description of the data behind its curves, worked out on your computer from the figure's script and data files: the column or variable names, their units where the header gives them, how many points each curve has, and whether the script rescales the values. The data values themselves are not sent. The plan is computed on your computer and applied to the canvas directly; one undo puts everything back.
> * **Picture of the whole canvas.** If the AI connection you chose can read images, a picture of the whole canvas as it looks now is sent with the request so it can judge the layout; the picture is used only for this request, and Tavotto does not keep or upload it.

要点与边界：

- 摘要字段与句子的对应：位置与大小 = `box_mm` / `size_mm` / `cell`；项目相对文件名 = `file`；图型 / 轴标题与范围 / 曲线与图例名 / 有无图例与色条 = `kind` / `axes` / `series` / `legend` / `colorbar`；各图已有的序号标签 = `label`（只取「(a)」形的文字本身、每图至多一个、最多 8 个字，维护者 2026-12-08 批准，句子已并入）；页面尺寸、期刊栏宽、你的要求 = `page` / `column_mm` / `instruction`。**句子没列的一律不发**：显示名、画布上的文字、刻度文字、网格记忆之外的版式记忆、数据含义（补句之前）。
  `gap_mm`（图间距）与 `same_as_prev`（与上一张是否一致，布尔）是由上面这些字段**在本机算出来**的派生量，不含新的信息；`grid` 是位置的一种表示。若维护者认为它们要单独写进句子，再改（见交回的待确认清单）。
- 「整张画布的图片」第 1、2 期**不发**（没有实现读图），句子先随文档登记并在应用内「连接 AI」页的外发说明里一并展示；**第 3 期接入读图（`drawingreview` 的判据：只有连接收图才发、订阅登录与确定不收图的型号不发）时才真的发**，发之前评审要核这句话与实现一致。
- **改写（第 3 期，维护者 2026-12-07 批准）**：「直接排」写入文档，原句末尾的「written nowhere until you apply it」不再成立，已改成 “The plan is computed on your computer and applied to the canvas directly; one undo puts everything back.”（中文 「方案在你的电脑上算出，并直接排到画布上；按一次撤销即可恢复原样。」）；这一句与「连接 AI」页、隐私政策逐字对应，由看护用例钉住。
- 应用内中文是新文案（维护者给的中文只是含义说明）：与英文原文**逐句对应**，放在「连接 AI」页的外发说明里，随文档的看护用例钉住（与 ADR 0223 §4.3 同一个做法）。
- **补句（数据含义，维护者 2026-12-07 批准，已并入上面第一句）**：数据含义只含变量名、单位、点数与是否经脚本变换，与单图助手同一份事实（`figure_facts.data_meaning_facts`），不含数值。

### 十一、评测

- **离线评测**（`scripts/eval/layout_story/`，不调真模型，进 CI 的轻量用例）：用合成画布（2 / 3 / 4 / 6 / 8 张图）覆盖三件事——**意图合法性**（构造合法 / 非法意图，核对规则逐条红绿）、**摘要体积**（每图字符数、总字数、≤ 12 张全量 / 超出降级、量不到的图如实标注）、**隐私看护**（在输入里**种入哨兵**：数据值、脚本路径、刻度文字、显示名、画布文字；断言它们**不出现**在摘要与提示里。不用「没有数字」当判据——轴范围本来就是数字）。
- **真模型评测**（后续，**每次先问维护者**，ADR 0223 §六的纪律）：同一批画布 × 若干句常见指令，判「意图合法率 / 选择题出现是否恰当 / 理由是否对得上图」；不进 CI。
- 每期用例都做**反证**：撤掉修复，对应用例必须红，并在提交说明里记「撤掉 X → 用例 Y 红」。

## 分期与验收

| 期 | 内容 | 验收 |
| --- | --- | --- |
| 1 | 画布级目标（`panel \| canvas`）+ `/api/layout-arrange/plan`（回答 + 待办 / 建议文字 / 逐图修改）+ 扇出成逐图卡（≤ 8） | 选中 0 / 1 / ≥ 2 张图的目标判据用例；扇出上限与超出提示；批卡同组、「全部应用」；扇出卡不自动续走改脚本；端点只算不写（断言没有任何写盘）；撤掉修复用例变红 |
| 2 | `layoutdigest` + 故事线提示（选择题、只给意图不给坐标、必带理由）+ `layout` 待办类 + 插件只读 `tavotto_layout_story` + 隐私句进文档与应用 + 离线评测 | 摘要体积与降级用例；隐私哨兵用例；意图核对逐条红绿；插件真 stdio 用例；隐私原文逐字用例；数据含义行只含变量名 / 单位 / 点数、不含数值，插件工具摘要零 `meaning` |
| 3 | 应用内「直接排」：`layoutintent` 核对 + 档 1 摆位翻译 + 一次 commit / ⌘Z / 自动检查点（高级版）；无授权只给建议；整张画布图片（收图时） | 合成画布逐例验证；无授权不写；撤销一步；意图被丢弃时退回按位置并说明；隐私句改写后再给维护者过目 |
| 4 | 插件 `tavotto_layout_arrange_plan` / `arrange_apply`（`echo_digest`、`base_revision`、`undo_token`，撤销复用 `annotate_undo`；无授权回 `pro_required`）；Python 版 `applyPlanToDoc` 与前端**严格同源对** + 黄金对拍；桌面 `agentMerge` 三方合并 | 同源对黄金用例；写入带 `echo_digest`；桌面开着时并进窗口一步可撤 |
| 5 | 主图跨格：`tavotto-pro` 求解器 `order` / `groups` / `span`（≤ 2 × 2 且 ≤ 整版一半）、`pro_api` 协议次版本、旧组件退回档 1 | 求解器单测 + 协议版本协商用例；旧组件退回档 1 的用例 |

## 对其它 ADR 的修订（各一段，指回本 ADR；正文在各 ADR 文件末尾）

- **0199 §十三**：「排多张图要等 MCP 能读写排版文档再说」改为由本 ADR 第 3、4 期实现；`intent` 加必填 `rationale`；开源侧核对规则落在 `engine/layoutintent.py`。
- **0206**：助手新增「画布级」来源（只出回答 / 待办 / 排版建议，逐图修改仍是单图方案卡；排版的「直接排」不出卡，沿用 2026-11-30 修订）。
- **0219 §九**：「数据含义」多一个出口——应用内**多图**调用（开关控制，补句经维护者批准后接入）；插件读图工具仍不带。
- **0223 §四.3**：外发说明多两句（整理多图 / 整张画布图片），原文见本 ADR「隐私」，同放「连接 AI」页。

## 后果

- 助手终于能回答「这几张图怎么排才讲得通」；免费用户得到建议与逐图卡，付费用户（第 3 期起）一句话直接排好，且一步可撤。
- 画布级调用多一个端点与一条提示词；量子图的代价（每图一次冷跑、总预算 60 s）沿用矢量助手的，大画布会有一部分图只有外框，摘要如实标注。
- 隐私面扩大了一档（多图的位置 / 图型 / 轴与系列名），每一项都对着已批准的原文逐项映射；超出原文的字段一律不发。

## 未做

- 不读图（整张画布图片）直到第 3 期；不做自动命名 / 自动 (a)(b)(c) 标签（读现有序号标签的隐私句已于 2026-12-08 批准并并入，写标签仍不做）。
- 不替用户改数据范围、不改图内样式（那是逐图修改的事）。
- 不做 Tavotto 之外的排版引擎；不做跨画布排版。

## 修订（2026-12-11）：外发说明不再放在「连接 AI」页

§十「隐私」里「放在『连接 AI』页的外发说明里」一项作废：维护者 2026-12-11 当面要求把弹窗里这段说明删掉（见 [0223](0223-agent-drawing-harness.md) 同日修订），改由 `docs/privacy.md` 承载——这两句英文原文本就逐字登记在隐私页（「Change plans in the assistant」），应用内只留「隐私政策」小字链接。第 3 期接入读图前，评审仍要核「整张画布的图片」这句话与实现一致；看护改为「原句逐字在隐私页、弹窗里没有这段说明」。
