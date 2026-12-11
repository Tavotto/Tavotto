# ADR 0210：推荐配色——许可清楚的配色目录、画布级色键表、样式面板里的「配色」一节

日期：2026-11-24 · 状态：**Accepted（设计维护者 2026-11-24 定稿；第一期分三个 PR 实现）**
**1.0 收敛纪律：新增产品能力。维护者 2026-11-24 裁决「现在就做」（不等 1.1），登记在 `docs/1.0-release-readiness.md` §1.8；
入口默认关（`PALETTE_UI = false`），关着时界面、文档、导出与 1.0 逐字节相同。**
相关：[0081 画布跟随样式](0081-canvas-follows-style.md)（override 的所有权、一次 commit）、[0083 目标身份](0083-override-target-identity.md)
（`artist_identity` = 显式 label 的摘要）、[0034 图例条目](0034-legend-entry-binding.md)（`follow_source`）、[0155 期刊库](0155-journal-catalog.md)
（「界面入口一个常量、开发键只在测试里设」的先例）、[0198 闭源高级版扩展](0198-closed-source-pro-extension.md)（许可边界）；
跟踪 #2160（RFC，验收条件照用）、#1487（导入 / 自建色图，第三期）。

## 问题

今天的配色只有样式里的 `palette`：`stylePresets.planStyle` 按元素在**每张图里的出现顺序**循环取色、每张图从第 0 色重新数。
组图里同一个实验组（Control、Drug A）在不同子图里顺序不同时就是不同颜色；名字叫「色盲友好」的方案配上具体几组也可能撞色
（实测：Okabe–Ito 的绿配 50% 灰，绿弱下 CAM02-UCS 色差只有 6.8；tab10 前 4 色里橙和绿在红弱下只有 1.6）。

## 决定

### 一、目录：两份 JSON，色值只有一处

- `src/tavotto/profiles/palettes.json`：许可宽松的方案（Okabe–Ito、Paul Tol、ColorBrewer、Crameri S 系列）。
- `src/tavotto/profiles/palettes_copyleft.json`：GPL 的期刊风格色板（ggsci 的 NPG、AAAS、NEJM、Lancet、JAMA、JCO）。
- 每个方案：稳定 `id`（`crameri.batlowS`）、`name`、`source`（指向文件里的 `sources` 表：名字、许可、网址、引用）、`kind`、`colors`，
  可选 `neutral`（方案作者自带的中性灰）；文件顶层 `neutral` 是没有自带灰时的对照色（`#A6A6A6`）。
- 前端经 `@palettes` / `@palettesCopyleft` 别名整份 import；引擎经 `engine/palettes.py` 读（加载、校验、按许可分档）。
  `web/src/lib/swatches.ts` 的 Okabe–Ito 改成读目录（第二个 PR），不再是第二份色值。
  前端的纯逻辑在 `web/src/lib/palette/`：`catalog`（目录）、`cvd`（色差与色觉模拟）、`colorKeys`（色键表）、`rank`（排序）、`plan`（落成 override）。
- 生成：`scripts/dev/gen_palettes.py`（只在升级来源版本时手动跑；运行时不依赖 cmcrameri / tol-colors）。

### 二、来源与许可

| 来源 | 许可 | 收法 |
| --- | --- | --- |
| Okabe–Ito | 事实性色值（`LicenseRef-Factual`） | 8 色，黑色最后 |
| Paul Tol（tol-colors 2.2.0） | BSD-3-Clause | bright / vibrant / muted / high-contrast；bright、vibrant 自带的 #BBBBBB 作中性色 |
| ColorBrewer | Apache-2.0，带致谢句 | Set1 / Set2 / Dark2 / Paired |
| Crameri 科学色图 v8（cmcrameri 1.10） | MIT | 分类 S 系列，只收对白底 ≥ 3:1 的颜色（细线、小点要看得见），每套最多 12 个 |
| ggsci 期刊风格 | GPL-3.0-or-later | 只在 copyleft 那份；名字写「风格」，不写「官方」 |

声明全文在 `THIRD_PARTY_NOTICES.md`；Crameri 请求的引用（Zenodo doi:10.5281/zenodo.1243862；Crameri, Shephard & Heron 2020）同时放进关于页。

### 三、GPL 色板的边界

开源版是 AGPL-3.0-only，收 GPL-3.0-or-later 的色值兼容；闭源高级版组件（ADR 0198 的 sidecar）不许带。边界是**文件**，不是字段：

- 闭源组件只许读 `palettes.json`；引擎侧调用方显式 `catalog(include_copyleft=False)`。
- 构建 / 运行时开关 `TAVOTTO_NO_COPYLEFT_PALETTES=1`：引擎不收 copyleft 那份；前端构建时加载 `@palettesCopyleft` 那份文件的那一刻换成空表
  （`web/src/lib/palette/copyleftEmpty.json`；四份 vite / vitest 配置都挂 `web/scripts/palette-copyleft-path.mjs` 的
  `noCopyleftPalettes` 插件，别名目标本身保持字面量，静态 import 判据读得出），产物里没有那些色值。
- 看护：`tests/test_palettes.py`（宽松那份出现 GPL 来源即红；关掉开关后目录里没有任何 copyleft 条目）。

### 四、色键表（画布级，存在文档里）

`FigureDocument.colorKeys`（缺省 = 没用过推荐配色，旧文档逐字不变）：

```
colorKeys: {
  version: 1,
  scheme: 'crameri.batlowS',          // 当前方案 id
  keys: [{ key: 'k1', slot: 'neutral' | 0..n, identities: ['l1:…'] }],
  owned: [{ panel, gid, prop, value }] // 配色写下的 override（判「手改过」用）
}
```

- **键的证据**：高 = 显式 label 的身份相同（`artist_identity`，ADR 0083，同名跨图同摘要），自动成组；
  中 = 归一化后同名（全半角、大小写、空格）但身份不同，界面上「并入」一键确认，确认后把对方身份记进 `identities`；
  低 = 没有 label，只列在「未处理」，不参与统一（不按位置、不按空间相邻猜）。
- 文档里只存引擎给的身份摘要，不存 label 原文（与 ADR 0083 同一条隐私线）；组名每次从 manifest 现读。
- **槽一旦分配就不动**：新键取下一个空槽；删键、重排图例、换图顺序都不换色。**换方案只换「槽 → 颜色」**，不重算「键 → 槽」。
- 色数不够时明说（换方案或合并键），不静默循环复用颜色。
- **中性对照**：名字像对照的（Control、Vehicle、WT、Sham、对照…）**只建议**用中性灰，用户点确认才生效。
  这是默认可改的点（维护者 2026-11-24 未定，按设计建议先做），见 §八。
- 用户手改过的颜色（override 存在、且不是 `owned` 里配色写下的那个值）不覆盖，界面列出跳过了几处。
  系列那一格盖着的窄端也算（引擎 `alias_covers`：柱形系列的填充色盖着每一根柱）：写系列会在同一次 commit 里
  清掉各根柱上的 override，所以单独改过某根柱颜色的系列整条跳过，不让那根柱的颜色被悄悄删掉。

### 五、推荐排序

- 硬约束：色数 ≥ 分类键数；正常视觉与三种色觉模拟（Machado 2009，严重度 100：红弱 / 绿弱 / 蓝黄弱；模拟结果夹回 sRGB 色域，按屏幕上看到的算）下，
  任意两键在 CAM02-UCS 里的色差 ≥ 10（实现与 colorspacious 对拍，golden 向量 `tests/golden/palette_cvd_vectors.json`）。
- 排序：四种视觉下的最小色差为主；细线 / 小点颜色对白底 < 3:1 时提示。卡片上只写一句结论（「四种色觉下都能分开 · 最小色差 21」），
  不过关时说清是哪两组撞色。
- 首批默认推荐 batlowS：一张画布第一次建色键表时，它过得了硬约束就用它，过不了就用排第一的。
  实测（目录里收的颜色，即对白底 ≥ 3:1 之后）：batlowS 前 3 色加灰最小色差 17.1、前 4 色加灰 10.2，5 组起不过 10，
  这时会换成排第一的方案。设计稿里 21.4 那组含 #C09036，它对白底只有 2.9:1，没收进目录。

### 六、界面：方向 A

样式面板里的「配色」一节：方案下拉 + 组列表；方案下拉打开弹层（搜索、「适合这张画布」排前、期刊风格放「更多」）。
悬停或 ↑↓ 改弹层底部的预览（这几组在这套方案下的颜色 + 一句结论），同时**整张画布上的所有面板**换成那套颜色（只改显示，不 commit），
Enter / 点选写入文档（一次 commit、一步撤销），Esc 关上画布还原、什么都不变。
画布预览不走 `svgPreviewStore`：那个平面按「一次手势、一张面板」设计（会话、账本、等图都是一张），多张图同时预览另起一个平面
`store/palettePreviewStore`，DOM 写法与还原账本共用 `lib/svgStyle`。平时挂位图的面板，预览期间临时改挂**这一版**确切的矢量 SVG
（`displayView.kind === 'exact'`）好有地方画；这一版没有矢量 SVG 的（raster 档、被内存预算清掉、还没画过）不拿别的图冒充，
弹层说「有几条选用后才看得到」。图例里的色块由 matplotlib 按系列重画，预览期间不跟着变，选用后新图一到就对上。
选用之后预览挂着，等各面板新一版 SVG 换上来再退场（不先闪回旧色）；这期间撤销了，就地还原。
第一次在一张画布上建色键表、有中等证据的组待确认时，出一次确认对话框（方向 C 的精简版）；B（画布底部胶片条）放二期。
色觉预览只改显示，不写文档。

### 七、写入路径与 1.0

- 配色只写 override（`line.color`、单色 `scatter.facecolor`、`bar_series.facecolor`），与手动改色同一条链路：
  plan → overrides → `documentStore.commit`，一次撤销；回到脚本仍走 prepare → verify → commit。
- 入口常量 `RECOMMENDED_PALETTE_UI`（`web/src/lib/paletteUi.ts`）2026-11-30 起为 `true`（维护者同意随 1.0 打开）；开发键 `tavotto.dev.paletteUi = '1'` 保留。
  常量为 `false`（撤回入口）时不渲染「配色」一节，界面上写不出 `colorKeys`；没有 `colorKeys` 的文档 `planStyle` 照旧按样式的 `palette` 循环上色（有了才让位）。

### 八、默认可改的点（实现照设计建议，维护者可以改）

1. 中性对照只建议、不自动生效（§四）。
2. 首批默认推荐 batlowS，过不了硬约束时换成排第一的方案（§五）。
3. Crameri S 只收 ≥ 3:1 的颜色（§二）——浅色留给柱、面积是第二期的事。

## 修订（2026-12-07）：没有图例名的系列也换色

用户在 1.0 beta 上手时报告：画布上有多张图，切换配色只有一部分图变了。查下来，没变的图里系列没有显式图例名（`identity` 缺席），按 §四「低 = 没有 label，只列在未处理，不参与统一」被整张跳过。用户的裁决原话：「没有图例名也换色。」

新规则（只改 §四 的「低证据」一档，高 / 中证据不变）：

- 没有图例名的系列仍**不进跨图的组**，也不进色键表（不存档、不存名字）。它们按 manifest 里的先后顺序，**各图各自**从方案的第 0 个颜色起依次取色；只有一个系列的图就用第 0 个颜色。
- 同一张图里有名字的组已经占用的槽跳过：免得同一张图里两条线同色。
- 这些系列与有名字的组走同一条写入路径：同一次 commit、同一次撤销；画布预览（§六）覆盖它们；手改过的那一格照旧不动（`owned` 判断）；样式登记过的格子照旧由配色接手。
- 色觉判定与方案排序的槽 = 各组的槽 + 无名系列用到而组里没有的数字槽。理由：同一张图里这些线同样要在四种色觉下分得开，不算进去等于对它们不作保证；它们用的槽与组的槽重合时不重复计。
- 「N 张图里的系列没有图例名，没有换色」这条提示删除；「图还没有画好」「图是位图」两条提示保留。
- 补色：方案选定之后才画好的图（manifest 刚就绪），自动按当前方案补一次色。只补从没被配色接触过（`owned` 里没有）的面板；每张面板一次会话里只评估一次（不会因每次渲染重复写，也不会在用户撤销后又补回来）；补色是单独一次 commit，进撤销栈，标题「配色：补上新画好的图」。写闸开着、没有手势进行中、没有可重做的历史（`future` 为空，否则这次 commit 会清掉 redo）三个条件同时满足才写，不满足就延后、不记已评估，渲染落账 / 手势登记与注销 / 文档变化时重试；只有评估完成（无可写，或 commit 真的落下）才记已评估。已知边界：用户把某张图的全部配色格都手动还原后，下次打开这份文档时它会被当作「没被接触过」补回一次。

## 修订（2026-12-08）：近乎单色的方案降权

1.0 前验收时发现：三组时排在前面的有 Crameri turku S——前三色是近黑、橄榄灰、深橄榄，最小色差够，却几乎是同一个颜色族，对读者并不「好分」。用户裁决（2026-12-08）：给 §五 的排序加次级降权。

- 主逻辑不变：硬约束（色数够、四种视觉下最小 CAM02-UCS 色差 ≥ `MIN_DELTA_E`）与组内按最小色差排序都照旧；`fits` 的含义不变。
- 新增 `RankedPalette.mono`：对本次用到的**数字槽**（中性灰不算）的颜色判「近乎单色」——至少 2 个数字槽（2026-12-09 由 3 改 2：两组的画布上 turku S 的黑 / 橄榄灰仍会排第一），且满足其一：平均彩度（CAM02-UCS a'b' 模长）< 12；或有色相的颜色（彩度 ≥ 5）至少 2 个、全部挤在不到 45° 的一段色相里。只有一个数字槽谈不上单色，不判。
- 排序键：过硬约束的在前 → 不单色的在单色的前 → 最小色差从大到小。单色的方案仍可选、仍在列表里，只是在同一档里排后；不单色方案之间的相对顺序与修订前逐项相同。
- 常见分类色板（Okabe-Ito、Tol、ColorBrewer Set1 / Dark2、ggsci 等）不受影响，由 `palette.test.ts` 看护。

## 修订（2026-12-09）：认不出数据系列就不上色（seaborn 小提琴被配色改坏）

用户报告：对 seaborn 小提琴图应用推荐配色，主体仍是默认蓝，内部的须线、箱体、中位数点却被涂成粉、绿、黄。根因有两处：「谁是系列」只看 manifest 的 `role`——小提琴主体是 `fill`（不在配色名单里），内部三条是无名的 `line`（在名单里）；无名系列又按 §四 2026-12-07 修订「没有图例名也换色」依次取槽，k 把小提琴 3k 条短线各占一个槽。`planStyle` 的配色循环、`ax.boxplot`（`patch_artist=False` 时箱体、须、帽、中位数都是 `Line2D`）同样中招。

这是错误上色（correctness），本期只做**不改坏**并如实说明；按类别给主体上色仍属 §「不做」里的第二期。

- 引擎事实（新叶子模块 `engine/seriesrole.py`，只用标准库与 matplotlib 公开 getter；manifest 加字段协议，不升协议版本）：
  - 元素字段 `palette_series: false`：这条 `line` 是装饰线。**只在判成装饰线时写、缺席 = 系列**（与旧后端同义，也让没有装饰线的图 manifest 逐字节不变；引擎不写 `true`）。
  - manifest 顶层 `palette_unclaimed`：数据型的 `fill`（`PolyCollection`，可见、没做颜色映射、数据坐标）的个数，只在 > 0 时出现（小提琴主体、`fill_between` 的带都算）。
  - 装饰线的判据（须同时满足，阈值是建议值，待 CompatBench 校准）：没有显式 label（`_` 开头不算）；点数不多于 5，且不同顶点不多于 2 个或为首尾重合的闭合小多边形（`boxplot` 的箱体）；同一 axes 内与它同色同线型的这类短线至少 2 条、落在至少 2 个不同位置，并且至少 3 条或形状一致。容器（误差棒 / 茎）的成员、3D 轴的线不参与。同一 axes 已认出成群的零件时，没有数据的无名线（`boxplot` 无离群点时的空 flier 线）一并算装饰。
- 前端：`collectSeries` 与 `planStyle` 的配色循环跳过 `palette_series === false`（装饰线不占循环里的颜色，也不进 `extractPalette`）。剔除之后一条系列都不剩、而 `palette_unclaimed > 0` 的面板整张不上色——这个结果不用另写判据，是剔除的自然结果；`canvasPaletteState` 另给 `unidentifiedPanels`（这类面板的张数），`PaletteNotes` 多说一句：「有 N 张图无法确定数据系列，未应用配色。」画布预览（§六）与写入走同一份计划，自动一致；写入路径不变（仍是一次 commit、一步撤销）。
- 已知边界：单个箱线图（`k=1`）的中位数线与须 / 箱不同色、组内只有一条，仍按系列处理；两条同色、同形、位置不同的无名 2 点线会被当成零件。这是阈值取向，由 CompatBench 校准后再议。

## 修订（2026-12-11）：脚本逐柱分了颜色的柱形图，按类别逐柱上色

用户报告：`ax.bar(groups, values, color=PALETTE)` 画出 A / B / C / D 四种颜色的柱子，应用推荐配色后四根柱变成同一个颜色。原因：整次 `ax.bar` 只是一条 `bar_series`，配色只写系列那一格，引擎再把它应用到每一根柱。样式的配色循环（`planStyle`）同样中招。

- 引擎事实：`bar_series` 元素加可选字段 `palette_groups`（`engine/seriesrole.bar_color_groups`）：每根柱属于第几种颜色，按首次出现编号；空心柱（`none` / 完全透明）与认不出的颜色记 `-1`。按**脚本原样**的颜色算（改过的读 `state.originals`），所以换过方案、单根改过色之后仍是同一份。整组同色时缺席，与旧后端同义。
- 颜色多于 `MAX_BAR_COLOR_GROUPS = 12` 种的柱组，颜色多半跟着数值走（渐变柱），写 `palette_series: false`，配色与样式的循环都不碰。
- 前端：`collectSeries` 把每种颜色当成一条没有图例名的系列（`SeriesRef.bars` 带那几根柱的 gid），各图内依次取槽；颜色写到 `….bar_k.facecolor`，仍是一次 commit、一步撤销。脚本里同色的柱配色后仍同色（强调一根柱的图保持强调）。有图例名的也这样处理：图例名说的是整条系列，不是某一种颜色，不进跨图的组。
- 让位：用户给整组手动上过色的，整条跳过；单根手改过的，只跳过那一根。配色或样式以前写在系列那一格的值，同一次 commit 里删掉（`PalettePanelPlan.removals`）。
- 样式的配色循环同样按分组逐柱写，`extractPalette` 按分组逐色提取；系列那一格已经有 override 时照旧按整组写，免得越过用户的颜色。
- 图例跟着柱走：一种颜色一项的图例（`ax.bar(..., label=[...])`，或手写的色块图例）里，每一项的来源是对应的那根柱（`legendmodel.bind_legend_entries` 的 `bars`，`manifest._legend_bar_candidates`），换色后示意一起变。只补原来没有来源的项与 label 恰好对上的项，存量绑定不动。手写色块的样子与柱不一致（例如另设了描边）时认不出，仍保持脚本原样。
- 已知边界：不多于 12 根的渐变柱分不出是不是按数值上色，会按类别换色，可以撤销。

## 不做（留给后续期）

- 数值色图（热图、等高线、`c=数组`）的目录色图注册：worker、冷重放、导出 .py、写回四处要注册同一份定义，第二期。
- 「按原色替换」（seaborn hue、箱线；逐柱着色已由 2026-12-11 修订处理），伴随元素（误差带、误差棒）挂到主元素；有序组走色阶、成对组走深浅，第二期。
- 自定义 / 导入（粘贴 hex、图片取色、.json，#1487）、从原图修复、预检里的一致性体检、导出成代码，第三期。
- 跨画布导入色键表、Agent / MCP 工具，第四期。

## 后果

- 新增两份数据文件、一个纯标准库模块、文档里一个可选字段；不改协议、不改引擎的 override 语义。
- 旧文档没有 `colorKeys`：打开、编辑、保存逐字不变。
