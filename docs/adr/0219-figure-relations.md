# ADR 0219：图的科研关系层——元素关系与一致性检查

日期：2026-11-28 · 状态：**Proposed（只定契约、边界与分期；实现分期见 §八）**
**1.0 收敛纪律：新增产品能力。维护者 2026-11-28 给豁免（「立项，给豁免，这些关系都开始做」），登记在 `docs/1.0-release-readiness.md` §1.8。**
相关：[0206 修改方案卡](0206-change-plan-card.md)（方案契约、守卫、按组取舍）、[0214 建议待办卡](0214-suggestion-todo-card.md)（提问 / 笼统修改 / 具体修改三分、`figure_facts` 事实块）、
[0030 统一检查与问题定位](0030-validation-and-problem-navigation.md)（问题只有一条链）、[0029 Style / Spec / Export 三层](0029-style-spec-profiles.md)（严重度只从 profile 来）、
[0034 图例项绑定](0034-legend-entry-binding.md)（`source_gid`、`follow_source` / `custom`）、[0017 显示回退 ≠ 几何权威](0017-display-fallback-vs-geometry-authority.md)、
[0178 数据出图 v2](0178-data-to-figure-v2.md)（配方里的误差含义）、[0208 Agent 加矢量元素](0208-agent-vector-elements.md)（统计标注、语义锚点）；
科学可视化理论体系：`docs/sciviz/validation-spec.md`（V-004 / V-006 / V-011、埋缺陷图集评测）、`src/tavotto/profiles/sciviz_guidance.json`（G-041 等）、
`docs/rules/repo/scientific-figure-review.md`（七问、规则纪律）；细则 `docs/rules/backend/legend-model.md`、`docs/rules/backend/profiles-and-preflight.md`、
`docs/rules/frontend/validation-and-problem-navigation.md`。

## 问题

维护者 2026-11-28 真机试用：示例图里图例「Blank」的标记颜色与曲线不一致，改图助手没发现。维护者问「Agent 能拿到完整的科研语义吗」——拿不到。
改图助手（及插件的宿主 Agent）今天只有三样输入：

1. **元素表**（`manifest` → 方案模型的元素视图）：元素、位置、可改属性与当前值；
2. **版面事实**（`engine/figure_facts.py`，0214 修订）：位置用词、数据占格、干涉结论、数据范围对坐标范围、点数；
3. **出版规范数字**（期刊 / 默认规范、预检结论）。

三样都是**逐个元素**的事实，**缺元素之间的关系**：哪个图例项代表哪条曲线、哪组误差线属于哪个系列、哪条线看右轴、哪张色条给哪张热图。后果：

- **发现不了不一致**：图例与曲线颜色不同、同一条件在两个子图里换了颜色、两张热图色标不统一——模型只看到两个独立的颜色值，问题面板也没有这类检查；
- **改图不会联动**：用户把曲线改成红色，图例示意（脚本自己设过示意线的 `custom` 项）、误差线、另一子图里同名的系列都还是旧色，改完反而造出新的不一致。

引擎其实早就知道一部分关系，只是散在各处、没有汇成一份：图例项的 `legend_entry.source_gid`（0034）、`manifest` 里的 `ErrorbarContainer` 分组、色条反查 `mappable`、twinx / twiny 孪生簇；
`ai_figure_edit`、`figureverify`、`changeplan` 各自按 `source_gid` 现查。#2342（未合入）在写入侧先补了两处：示意线改色时同色的标记填充 / 描边跟着改；
密集曲线的标记被 `dense_curve` 拦下时绑到它的图例项 `handle_marker` 一并拦下——它是写入时的处理，**还不是比对**。

## 决定

### 一、关系层：引擎认出科研实体与关系，写成一份只读事实

- **实体**：数据系列（线 / 散点 / 柱 / 填充）、坐标轴（含孪生轴）、图例项、误差线、色条、子图、显著性标记、标注（文字与箭头）、子图编号。
- **关系**（有向、带类型）：`legend_entry → series`、`errorbar → series`、`series → axis`（双轴时看哪根）、`colorbar → mappable`、`same_condition`（跨子图同名）、
  `significance → groups`、`annotation → target`、`panel_label → panel`、`axis_label → axis`。
- **在哪认**：artist 对应只在 worker 里有，所以**在 worker 建 manifest 时认**，写成 manifest 上一份只读字段 `relations`（同 V-001 / V-002 的事实通道：worker 算事实、下游只读）。
  下游——`figure_facts`、预检、方案守卫、插件——一律只读这份，不各自再查 `source_gid`。
- **依据只有三种**：渲染几何、artist 属性、matplotlib 自带对应（legend handle 来源、`ErrorbarContainer`、`Colorbar.mappable`、twin 共享、`Annotation.xy`）。
  不读脚本、不读数据文件、不跑额外代码。
- **两档把握**（仿 `interference` 的确定 / 风险）：
  - `certain`：matplotlib 自带对应或同一 container 给出的关系；
  - `inferred`：只能靠几何或文字推断的（代理图例按标签唯一对上、星号与横线跨哪几组、箭头离哪个点最近）。
  现有 `legend_entry.source_gid` 与 `follow_source` 是编辑行为，不是来源证据：0034 可能按样式指纹、标签或位置选源。即使指纹与标签都唯一，也不能据此升为 `certain`。只有能独立确认创建图例时使用的实际 artist 对象，并把它映射到同一面板的系列，才可判为 `certain`；否则标 `inferred` 或不建关系。此阶段不改 0034 的既有绑定行为（2026-12-02 起确证与猜测不一致的项除外，见 §四 修订）。
  **认不准就不认**：几个候选都对得上、或推断依据不唯一时不建这条关系（0034 的「绑错一条比不绑更坏」）。
- **结构化、有界、确定性**：实体与关系按 gid 排序；每图实体、关系、发现各有上限（超出截断并记 `truncated`）；同一份渲染 → 逐字节相同的 `relations`（它进提示词与缓存键）。
  认关系出错 / 超时 → 这一张图 `relations` 记 `status: unknown`，下游少说、不报、不显示「已通过」，不拖垮出图、出方案与预检。
- **只认这张面板自己那份渲染**（0017）：显示回退借来的 manifest 不产生发现。

### 二、关系清单与一致性检查

严重度只用 `publication.json` 已有的 `error` / `warn` / `suggestion`，每条预检 id 在 profile 登记；按七问的规则纪律：`basis: encoding` 用 `warn`、其余数据语义类用 `suggestion`，
**只有 `certain` 的发现进问题面板**，`inferred` 的只作为事实给助手。每条在实现那期 PR 里先写进 `validation-spec.md`（V-012 起），上调严重度前过「埋缺陷图集」评测。

| 关系 | 检查项 | 严重度 | 不报的情形 |
| --- | --- | --- | --- |
| 图例 ↔ 系列 | 示意线色 / 线型 / 标记形状 / 标记填充与描边 / 面色与源不同；线宽差异只作事实 | `warn`（encoding：图例指错了数据） | 已独立核实来源且渲染样式一致的项（`follow_source` 本身不算核实）；没有确证来源的项（代理图例按标签对上的只给助手）；标记大小（`markerscale` 常有意放大）；脚本用整图统一的灰色示意 |
| 误差线 ↔ 系列 | 误差线颜色等于**另一个**系列的颜色；误差类型 SD / SEM / CI 能否从图内文字 / 图例 / 轴标签得知 | 颜色：`suggestion`；类型：不出 issue，照 V-004 进「需要你确认」 | 误差线与自己系列同色或中性灰 / 黑；配方已知含义（0178）时列事实不提问；图中没写就如实说「图中没写误差线代表什么」，不猜 |
| 同一条件跨子图 | 同一图例标签 / 同名系列在不同子图颜色或标记不同 | `suggestion` | 只有一个子图；标签只出现一次；同名但子图本身用颜色编码别的变量（色图映射的系列） |
| 色条 ↔ 映射数据 | 色标范围截掉了数据（饱和）；多张同标题热图色标范围不统一 | `suggestion` | 用户显式设了 `vmin/vmax` 且色条带延伸箭头（`extend`）；色图是否合适沿用现有 `discouraged-colormap` / `palette-semantic`，不另立一条 |
| 双坐标轴 ↔ 系列 | 哪条线看哪根轴（事实）；轴标签 / 刻度着色与它的系列色对不上（左轴着了右轴系列的色） | `suggestion` | 轴没着色（默认黑）；双轴本身不报（G-041 明确不做成规则） |
| 轴标签单位 ↔ 数据量级 | 缺单位；单位与量级明显不符 | 不出 issue，只给助手（只提示不断言） | 无量纲量、计数、类别轴；**不凭取值落在 [0, 1] 猜归一化**（validation-spec 登记的伪规则） |
| 显著性标记 ↔ 组 | 横线端点落不到任何一组上；星号不在横线上方 | `inferred` 为主，只给助手；评测后再议进面板 | 认不出横线与星号的配对 |
| 子图编号 ↔ 子图 | 编号跳号 / 重号、顺序与阅读顺序不符、风格不统一（大小写、括号、字号、粗细） | `suggestion` | 只有一个子图；编号是画布标注（0199 一键排版另管） |
| 标注箭头 ↔ 目标 | 箭头指向坐标范围外或空白处（离最近数据远） | `suggestion` | 文字注释没有箭头；目标是图内另一元素而非数据点 |

**数据本身的含义**（变量是什么、n、是否归一化）要读脚本 / 数据文件，触及隐私边界——**登记为后续，单独讨论，本 ADR 不做**。

### 三、出口 (a)：改图助手的事实块

- `figure_facts` 的总预算不变（`MAX_LINES = 40`、`MAX_CHARS = 4000`，提示词体积与缓存口径不变），改为**分段配额**：
  关系发现预留 ≤ 12 行 / 1,200 字，排在版面事实**之前**（今天是从头截断，排在末尾的多子图时最先被砍）；按严重度、再按 gid 排；
  一致的关系只对实际核对过的对象给否定事实。部分核对时可说「已核对的图例项未见不一致，其余未能确认来源」；若未核对任何配对、结果未知或截断，不得说整图已核对。预留没用完的还给版面事实。
- 双轴归属这类中性事实排在版面事实之后，额度不够时先省它。
- 提示规则（并进 0214 的三分）：**提问**——指出不一致、说怎么修；**笼统的修改 / 按规范**——每处不一致列一条待办并给出修正；
  **具体的修改**——不擅改别的，但按 §五 把联动项列进同一组。插件的宿主 Agent 经现有读图工具拿到同一份事实。

### 四、出口 (b)：「问题」面板

- 判据只有引擎这一份：worker 写进 `relations` 的发现已经是结论，`preflight.py` / `preflight.ts` **只折叠、不重算**（前端不移植认关系的逻辑）。
  折叠是同源对，进 `docs/rules/repo/` 的同源对总表，golden `relation-*` 对拍，第 1 期登记。
- 每条 issue 指得出对象（主语 = 不一致的那一方，如图例项）、`detail` 写另一方，定位走 `focusObject()`（0030）。
- 一键修复：能接现有覆盖的接——图例 ↔ 系列接「让图例跟随曲线」（写 `binding: follow_source`，0034 已有），是用户点的单项按钮；只在确认写入后绑定会指向这次核实的同一条曲线时提供，不能让 0034 的样式猜测代替目标校验，
  **不进「全部修复」的批量**（守 sciviz 规则「不自动修」）；跨子图颜色、色标范围这类「该以哪边为准」的不给一键修复，交给助手方案。

  **修订（2026-12-02，真页面验收）**：「只在写入后绑定会指向这次核实的同一条曲线时提供」按原样会让最典型的场景永远没有按钮——脚本在 `legend()` 之后把 A 的示意改成 B 的颜色，
  0034 按样式指纹把 A 项猜成 B（`follow_source`），确证来源却是 A。改为引擎侧让**确证高于猜测**：`legendmodel.bind_verified_sources` 在某项有确证来源、
  而 0034 的 `sources[j]` / `source_gids[j]` 是另一个对象（或没绑）时，把编辑绑定改指确证那条，`default_binding[j] = "custom"`（示意此刻并不跟它一致，保持脚本原样的外观）；
  确证与 0034 一致、色带（`ramps`）、定格的格子（`frozen`）不动。副作用是对的方向：此后只改 B 的颜色，A 的示意不再跟着变。前端门控（`legend_entry.source_gid == legend_style_source`）不变，此时自然通过。

### 五、出口 (c)：改图联动

- 用户（或方案模型）改一个系列的颜色 / 标记 / 线型时，方案按 `certain` 关系把联动项列进**同一组**：它的 `custom` 图例项示意（`follow_source` 的会自己跟，不列）、它的误差线、跨子图同名系列。
- 联动项在卡上是组内的子行，**默认勾上、可逐行取消**；一次 commit、一步撤销（0206）。`inferred` 关系不联动。
  **修订（2026-12-01，维护者选 A）**：跨子图同名系列在第 1 期只能是 `inferred`（只按名字对上），按上一句永远不会出现。改为：它也列成子行，
  但**默认不勾**、行尾注明「按名称对应」，由用户自己勾；不进 `candidate_patches` 与「修改后」那张图（改后值另经一次渲染核实）。其余 `inferred` 关系仍不联动。
  共同前提：联动元素此刻的值与系列此刻的值相同（本来就不一致的交给问题面板 / 助手）；母改动没生效时联动行一并去掉。
  实现：`changeplan.link_changes` 把联动行并进同一组（带 `link`），`build_plan` 编号 `g1.l1`；`apply_groups` / `applyGroups` 同源对加一条规则——带 `key` 的改动要组与它自己都勾上才写（golden 追加）。
- #2342 的两处写入侧处理（示意线改色带动同色标记、`dense_curve` 连带拦图例标记）第 1 期改为读关系层，不再各自查 `source_gid`。
- 不另加设置项：关掉修改方案卡开关时联动不出现；整个关系层的逃生口见 §七。

### 六、隐私与安全

只读渲染结果（worker 里已有的 artist 与 manifest）；不读数据文件、不读脚本源码、不执行额外代码、不联网；发给模型的只有结构化事实（关系类型、元素名、颜色 / 线型等样式值、一句结论），不带数据点。

**例外（修订 2026-12-02）**：第 4 期「数据本身的含义」会读脚本运行时传给画图调用的变量名、以及脚本读进来的数据表的表头，范围与出口见 §九；其余关系仍按本节。

### 七、默认与逃生口

默认开（随 0206 修改方案卡与问题面板）。`TAVOTTO_NO_FIGURE_RELATIONS=1`：worker 不写 `relations`，事实块、预检、方案与今天逐字节相同。
没有关系发现的图，事实块、预检输出与今天逐字节相同（看护用例在第 1 期）。

### 八、分期（每期独立 PR）

1. **核心 + 图例 / 误差线 / 跨子图 + 出口 (a)(b)**：`relations` 字段与两档把握、上限与 unknown；图例 ↔ 系列（迁 #2342 两处）、误差线 ↔ 系列、同一条件跨子图；
   事实块分段配额；预检折叠与 golden、同源对登记；V 规格；真 worker 防误报用例（含 Blank 那张示例图，记下它落在哪一档）。
2. **色条、双轴、单位、子图编号**。
3. **显著性标记、标注箭头、改图联动 (c)**（联动的卡片界面先给维护者看、过 agy）。
4. **数据本身的含义**（修订 2026-12-02，维护者批准，见 §九）。

#### 第 1 期验收：外观相同，不代表来源相同

真 worker 基线（Linux，main `68ac817b`，Matplotlib 3.10.8；合成数据，不是维护者原图）：画蓝色 `Blank` 和红色 `Catalyst` 两条线，标记都用 `o`。用下列三例，记录 `relations`、助手事实和「问题」面板：

| 用例 | 图例如何创建 | 预期 |
| --- | --- | --- |
| 正常对照 | `ax.legend([blank, catalyst], ["Blank", "Catalyst"])` | 实际配对核实后不报不一致；只改 Catalyst 不改变 Blank 的图例示意 |
| 真来源、样式冲突 | 同上；把 `leg.legend_handles[0]` 的线色、标记填充和描边设为红色 | 若捕获到实际 artist，报 `Blank` 图例与蓝色 Blank 曲线不一致，而不是把示意线认成 Catalyst；未捕获到证据时不声称已核对 |
| 同外观的代理 | 首项换成未绘入坐标轴的红色 `Line2D([], [], color="red", marker="o")`，标签仍为 `Blank` | 不产生 `certain`、确定性问题、单项修复或联动；另一项核对成功也不能说整张图已核对 |

旧行为已复现：后二例的 `Blank` 都给出 `source_gid: axes_0.lines_1`（Catalyst）与 `follow_source`；只把 Catalyst 改为品红，Blank 的红色示意也跟着变了。再用绿色代理作对照：仅凭唯一标签也会写出 Blank 的 `source_gid`，但 `custom` 同样不是来源证据。覆盖受支持的 Matplotlib 最低版本与随应用版本；若提供修复，另测只改被核实的图例项、一步撤销、脚本字节不变。维护者原图另测，并如实记录落在哪档。

### 九、修订（2026-12-02）：数据本身的含义（第 4 期）

维护者 2026-12-02 定：要能发给 AI；只发描述、不发数值；隐私说明原文已批（见下）。

**认什么**（每条画出来的系列，按 gid）：

| 事实 | 依据（只认运行时实据，不读脚本文本猜） | 认不出时 |
| --- | --- | --- |
| x / y 的变量名 | 画图调用（`plot` / `scatter` / `errorbar` / `bar` / `barh` / `fill_between` / `step` 等）实际收到的参数：pandas `Series.name`、xarray `DataArray.name`；`data=` 形式的列名字符串 | 不说 |
| 单位 | 变量名末尾的 `(单位)` / `[单位]`；xarray `attrs["units"]` | 不说 |
| 点数 | 画出来的系列的点数（已有 `point_count`） | — |
| 是否经脚本变换 | 变量名恰是脚本经 pandas 读入（`read_csv` / `read_excel` / `read_table`）的某张表的列、且长度相同时逐值比：相同 = 「与文件里该列一致」；不同 = 「数值经脚本变换过（与文件里该列不同）」 | 不说；**不凭取值落在 [0, 1] 猜归一化**（validation-spec 伪规则） |

- 只认上面这些；样本量 n（重复数）、分组含义等**不认**——认不准就不认。
- **名字不是数值的保证**：无表头的表、宽表（时间点 / 剂量当列名）会把数据变成「列名」。名字能解析成数字或日期的一律丢弃；每个名字截到 40 字，每图至多 24 条系列。
- 捕获只观察、不改调用结果、任何异常吞掉（同 `install_legend_capture`）；`TAVOTTO_NO_FIGURE_RELATIONS=1` 一并关掉；什么都没认出时所有输出逐字节不变。

**存在哪、去哪**（出口比 §三 窄）：

- **不进 manifest**：worker 把它写成渲染缓存里的单独文件，只由「改图助手的方案请求」（`changeplan` 助手来源，含该方案的批注重改）读取，作为 `<figure_facts>` 里的一段（在总预算 `MAX_LINES` / `MAX_CHARS` 之内，排在关系事实之后、版面事实之前，额度不够先省）。
- **不进**：审阅意见交给 Agent（那一节承诺不发脚本与数据）、画布绘制对象编辑的摘要、插件宿主 Agent 的读图工具、问题面板 / 预检（不是 issue，不进 `ISSUE_CHECKS`）、诊断包、审阅分享上传。各出口加看护测试。

**隐私说明原文**（维护者 2026-12-02 批准，逐字进 `docs/privacy.md`「Change plans in the assistant」）：

> * **What the data means.** To help the assistant check that the figure says what the data is, the plan request also carries a short description of the data behind each curve, worked out on your computer from the figure's script and the data files it reads: the column or variable names, their units where the header gives them, how many points each curve has, and whether the script rescales the values (for example, divides by the maximum). The data values themselves are not sent.

同节 *What is sent for the plan* 那句相应改为（维护者 2026-12-02 批准）：「Scripts, data values, project files, paths and computer details are not sent in this step (apart from the short description of the data below).」

## 后果

- 助手与问题面板第一次能说「图例和曲线对不上」；改一条线不再留下半截不一致。
- manifest 多一个字段、worker 建表多一点开销（有上限）；预检多一组同源折叠要维护。
- 发现只用于提示与方案，不改用户脚本、不自动修；误报的代价由「只报 `certain`」与图集评测压住，代价是一部分真问题（代理图例、推断的显著性配对）只在助手那里出现。

## 未做

- 数据本身的含义的样本量 n（重复数）与分组含义：认不准，不做（§九）。
- 不做跨图（跨排版里不同图）的关系；不让模型自己建关系；不用多模态模型看图判断一致性。

## 修订（2026-12-07，ADR 0235）：数据本身的含义多一个应用内出口——多图调用

维护者 2026-12-07「数据含义给模型」（[0235](0235-multi-figure-layout-assistant.md) §九）：§九 的那份数据含义（变量名、单位、点数、是否经脚本缩放）可进**应用内的多图排版调用**，每张图一份 `meaning`，由**一个开关**控制、关着一字不发。出口清单的其余各项**不变**：不进插件宿主 Agent 的读图工具（含 `tavotto_layout_story`）、审阅分享、诊断包、问题面板。
隐私说明已在 §九 原文之上补了一句（多图调用也带这份描述；维护者 2026-12-07 批准，见 0235「隐私」）。出口在代码里是**闭集白名单**：只有单图方案 `_change_plan_compute` 与多图排版 `_VectorFresh.meaning_for`（仅由 `_layout_arrange_digest` 调用）两处读 `read_data_meaning`，且都在同一个开关 `wants_data_meaning` 的分支里；`tests/test_data_meaning.py` 的看护用例按这个闭集断言，多一处读取就红。
「不做跨图关系」仍成立：摘要里「与上一张是否一致」只是本机算的布尔事实（轴标题 / 范围 / 系列名是否相同），不进关系层、不进预检。

## 修订（2026-12-14，#2890）：代理图例句柄与「图内改不全就改走脚本」

v1.0.0 真机验收：助手把 treated 曲线改成灰色虚线，只改了线层；同一系列的点层、脚本自己画的 `plt.Line2D` 代理图例示意都还是旧样子，图例与曲线从此对不上。
维护者 2026-12-14 裁决：选方案 B，并同意修订 §一「代理句柄不建关系、不出问题」。

- **不扩关系词表，不建新关系类型。** 代理句柄仍不是 `certain`：来源没有确证，它的联动不进 §五 的联动行。
- **新检查 `legend-handle-style-mismatch`（`warn`，界面「需留意」）。** 只在三件事同时成立时报：图例项没有确证来源（确证了的归 `legend-style-mismatch`）、示意是画了线的 `Line2D`、图例**文字**恰好对上同一子图里**一条**线系列（点层不算候选）；且颜色或线型与那条线不一致（线宽、标记常有意不同，不比）。对不上、或对上多条（含数据出图模板里 `line | 分组` 与 `points | 分组` 以外的重名线）一律不报。
  事实由 worker 写在图例项元素上：`legend_proxy_source`（对上的线）与 `legend_proxy_mismatch`（`engine/legendmodel.proxy_series_match`，判据唯一出处）；预检两侧 `preflight.py::_check_legend_handle_style_mismatch` ↔ `preflight.ts::checkLegendHandleStyleMismatch` 只折叠，文案复用 `legend-style-mismatch` 那套，golden `legend-handle-*` 看护（唯一匹配且不一致 → 报；无来源 / 对上多条 → 不报；一致 → 不报）。同样不阻塞改动事务（`NON_BLOCKING_RULES`）。
- **改系列颜色 / 线型而图内覆盖改不全时，整条意见改走脚本。** 「改不全」= 同一子图里还有同一逻辑系列的其它部件（`same_label_gids`：label 的「分组」段相同的线层 / 点层），或有代理示意按文字唯一对上这条线，而这份提议没有同时改它们。
  `changeplan.route_partial_series` 在 `link_changes` 之后把这条意见的全部组拿掉，记 `unhandled {reason: needs_script, note: partial_series}`；沿用 `needs_script` 的既有通道转给脚本修改方案（改 PALETTE / LINESTYLES 这类源头），卡上那一行换成专门的一句话。同一份提议里模型已经把点层与示意线一并改了的，原样放行。
- 不改用户脚本、不自动修；`same_label_gids` / `legend_proxy_*` 是只读事实，不进文档、不进 override。
