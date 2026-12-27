# C. 科学图形检查规格（V-xxx）

规则的判据实现以 `src/tavotto/profiles/publication.json`（severity）加两侧求值器（`engine/preflight.py` / `web/src/lib/preflight.ts`）为准，本文是每条规则的**规格全文**。
不要为了凑数量造规则：只有证据能支撑、误报可控的条目才进这里；品味类条目永不进，见 `sciviz_guidance.json` 的 `basis: taste`。

每条必填：ID · 预检 id · basis · 科学依据 · 适用条件 · 检测所需信息（写明现在**有没有**）· 检测逻辑 · 严重度 · 误报风险 · 修复建议 · 测试案例（正常 / 边界 / 错误 / 判不了）· 状态。

现有 5 条科学类规则按 basis 归位如下（判据不变，只登记依据）：

| 预检 id | basis | 对应 G |
| --- | --- | --- |
| `bar-without-errorbar` | statistics | G-012、G-050 |
| `fit-without-ci` | statistics | G-008 |
| `discouraged-colormap` | visual | G-022 |
| `palette-semantic` | visual | G-022 |
| `palette-line-markers` | visual | G-024 |
| `log-axis-nonpositive` | encoding | G-001（V-001） |
| `bar-baseline-truncated` | encoding | G-002（V-002） |
| `legend-style-mismatch` | encoding | —（V-012；图例与它代表的系列样式不一致；规格全文在 `docs/rules/backend/profiles-and-preflight.md`） |
| `errorbar-color-mismatch` | encoding | —（V-013，ADR 0219） |
| `condition-style-mismatch` | visual | —（V-014，ADR 0219；worker 只产 inferred，暂不进问题面板） |
| `colorbar-range-clipped` | encoding | —（V-015，ADR 0219 第 2 期） |
| `twin-axis-color-mismatch` | encoding | —（V-016，ADR 0219 第 2 期） |
| `annotation-target-outside` | encoding | —（V-017，ADR 0219 第 3 期） |
| `axis-label-missing` | visual | G-032（V-018） |

`palette-line-markers` 的「没有 marker」：曲线自己的 `marker` 为空，**并且**同一坐标轴里没有一个散点系列画的是这条线的点。
数据出图的「点 + 折线」把线和点画成两个元素，点算这条线的 marker。判据三条同时成立才抵消：散点画得出来（`visible` 不为假、`alpha` 大于 0）；
散点填充色与曲线同色（颜色写成文字才比较，逐点着色不比）；两者是同一批数据（`data_fingerprint` 摘要相同，或有限坐标数相同——曲线遇缺失值会断开，
摘要里留着 NaN 行而散点没有，所以退一步认有限点数；不比较数值）。指纹缺席或状态不是 `ok` = 判不了，保持报告。看护 `tests/test_preflight_line_markers_scatter.py`
与 golden 向量 `line-markers-*`（两侧求值器 `_scatter_marks_line` / `scatterMarksLine`）。

### V-001 对数轴上有画不出来的数据

- **预检 id**：`log-axis-nonpositive` · **basis**：encoding · **状态**：已实现（#2111；维护者 2026-11-21 给豁免、定 warn）。看护：`tests/test_preflight_log_axis.py`。
- **依据**：
  - FDV 第 3 章，0 永远不能出现在 log 轴上（p.20）[原文]。
  - 负值的情形：log 在 x ≤ 0 处无定义 [推导]。
- **适用**：尺度为 `log` 的那一维。
- **检测所需信息**：
  - 轴尺度：manifest 里有。
  - 数据值：manifest 里没有，由 worker 新增只读事实，与 `data_fingerprint` 同一路径、同一预算。
- **检测逻辑**：
  - 只数三类可见元素的有限值 ≤ 0：线 `xydata`、散点 offsets、误差线段端点。误差线下端单独计数。
  - 只数这一维真正经过该轴 `transData` 的坐标（`contains_branch_seperately`），以排除 `axvline`、`axhspan`、`transAxes` 等。
  - 排除柱、直方图、`fill_between`、色条。
  - twin 轴按各自的轴归属计数。
- **严重度**：warn · **修复**：`fix: none`。不自动修，因为改用 symlog、删点还是换线性轴，是科学决策。
- **误报风险**：低。已在 matplotlib 3.11.2 上用 15 种写法验证过原型。
- **测试**（全表见研究方案 §5.3）：
  - 正常：全为正。
  - 错误：线、散点、误差线下端 ≤ 0。
  - 边界：NaN、symlog、隐藏元素、twin 轴、混合变换、柱 / 直方图 / 填充带。
  - 编辑：override 把 `yscale` 改成 log 后出现，撤销后消失。
  - 判不了：超出预算时不出 issue，不冒充判过。

### V-002 线性轴上柱的基线被截掉

- **预检 id**：`bar-baseline-truncated` · **basis**：encoding（**这是 Tavotto 的工程归类**：FDV 把截断柱标为「misleading」，没有贴 wrong）· **状态**：已实现（维护者 2026-11-21 定 warn、`fix: none`、归 `lines`，1.0 豁免与 V-001 同一行）。看护：`tests/test_preflight_bar_baseline.py`。
- **依据**：
  - FDV 第 17 章，「Bars on a linear scale should always start at 0.」（p.209）[原文]。
  - 注意：GoG p.92 反而说条形的定义本身不要求底在零，所以不能拿它当支持证据。
- **适用**：线性轴上的柱组，横柱看 xlim。
- **检测所需信息**：
  - 柱底与柱高：worker 有，manifest 没有，与 V-001 共用同一条事实通道。
  - 轴范围：manifest 里有。
- **检测逻辑**：
  - 先取共同基线，即最底层所有柱的底都相同。
  - 共同基线不在可见范围内时报。
  - 没有共同基线（浮动柱、甘特图）时不判。
  - 差值柱（有正有负、0 可见）不报。
- **实现口径**：worker 只读事实 `bar_baseline` 只记基线（只看可见柱、直角坐标轴、竖柱 y / 横柱 x，堆叠上层与浮动柱不收）；
  范围与尺度由规则从同一 axes 元素的 `[xy]lim` / `[xy]scale` 读，尺度正是 `linear` 才判；可见范围按 min / max 取闭区间。
  直方图（`hist` 也是 `BarContainer`）按同一规则判。全文见 `docs/rules/backend/profiles-and-preflight.md`。
- **严重度**：warn · **修复**：none（MCP 手修提示只说两种改法：从 0 起，或改成点图）· **误报风险**：中。
  已知会报、尚未裁决的写法：inset 放大图、断轴图的上半幅、逐柱循环画的瀑布 / 甘特图（每个容器一根柱，天然有共同基线）。
  仓库里含柱的真脚本实测都不报：figurebench `grouped_bars` 与 examples / compat / acceptance 共 10 份量到了柱；
  `ca_projections` 只有极坐标柱，不发事实；另 5 份跑不起来（要命令行参数、没有 `main` 入口、缺 pandas），未执行。
- **测试**：
  - 正常：0 可见。
  - 错误：柱高 5、8，ylim 设为 4–9。
  - 边界：浮动柱、堆叠柱的上层、差值柱、横柱、log 轴上的柱（不在本条判）。
  - 判不了：柱数据量不了时不出 issue。

### V-003 数据点落在轴范围之外

- **basis**：statistics · **状态**：待评估。
- **依据**：GoG §9.1.8（p.219）[原文]；FDV 第 3 章，超出轴范围的数据会被丢弃（p.13）[原文]。
- **检测所需信息**：数据值（缺）、轴范围（有）。
- **逻辑**：数据元素有一部分有限值落在 lim 之外时，按元素给出个数。
- **严重度**：suggestion。
- **误报**：中。有意放大是常见用法，所以只提示「有 N 个点在画面外，汇总仍包含它们」。
- **测试**：
  - 正常：全部在范围内。
  - 错误：ylim 裁掉了 3 个点。
  - 边界：inset 子图、autoscale 带的 margin。
  - 判不了：超出预算。

### V-004 误差线没有写明代表什么

- **basis**：undecidable · **状态**：规格已定，数据出图那部分由 ADR 0178 那条线实现。
- **依据**：FDV 第 16 章（p.189）[原文]；GoG §7.2（p.131）[原文]。
- **检测所需信息**：
  - 误差线：有。
  - 含义：只在数据出图的配方里有。
  - 图注：没有，它在稿件里。
  - 图内文字：有。
- **逻辑**：
  - 图内文字含 SD / SEM / s.d. / CI / 标准差 / 标准误：不列。
  - 配方生成的图：列出事实，如「误差线为 SD（自动选的）」，附 `SD | SEM | 95% CI` 一键切换。默认 SD 时默认列入（维护者 2026-11-21 定）。
  - 用户脚本画的误差线：列一条「这些误差线代表什么？请在图注写明」。
- **严重度**：不出 issue。只进「需要你确认」，不计数、不报警。
- **误报**：不适用，因为不报警。
- **测试**：
  - 正常：图例写了「± SEM」。
  - 边界：配方 `mean_sem` 已知时列事实，不提问。
  - 错误：误差列名为 `err` 时不许被标成 SD。
  - 判不了：用户脚本画的误差线，列出问题行。

### V-005 同一面板里类别色超过约 8 种

- **basis**：visual · **状态**：待评估。
- **依据**：FDV 第 19 章（p.234）[原文]；VAD §10.3.1（p.226–229）[原文]。
- **检测所需信息**：元素颜色（有）。
- **逻辑**：同一 axes 里离散数据元素的不同颜色数超过 8 时报。连续色映射的元素（有 cmap 的）不算。
- **严重度**：suggestion · **误报**：中。
- **测试**：
  - 正常：5 条线。
  - 错误：10 条不同色的线。
  - 边界：colormap 散点、灰色背景线。

### V-006 小倍数面板的 y 范围不一致

- **basis**：visual · **状态**：待评估。
- **依据**：FDV 第 21 章（p.259）[原文]。
- **检测所需信息**：
  - 轴范围：有。
  - 是否同一量纲：没有，用「轴标题文本相同」作启发。
- **逻辑**：同一行或同一列里，轴标题相同、y 范围不同的面板。
- **严重度**：suggestion · **误报**：中。图注可能已经说明，而图注不在图上。
- **测试**：
  - 正常：范围相同。
  - 错误：标题相同、范围不同。
  - 边界：标题不同、只有一个面板、共享轴。

### V-007 抽象数据上用了 3D 轴

- **basis**：visual · **状态**：待评估。
- **依据**：FDV 第 26 章（p.305）[原文]；VAD §6.3（p.117）[原文]。
- **检测所需信息**：`axes3d` 角色（有）；数据是否为真实三维形状（没有）。
- **逻辑**：3D 轴上只有柱，或者是饼。
- **严重度**：suggestion · **误报**：中高。真实三维数据很常见，所以只对 bar3d 类报。
- **测试**：
  - 正常：曲面图。
  - 错误：bar3d。
  - 边界：3D 散点。

### V-008 类别横轴上连了线

- **basis**：visual · **状态**：待评估。
- **依据**：VAD §7.5.1（p.156）[原文]。
- **检测所需信息**：刻度是否为文字（有，启发）；线元素（有）。
- **逻辑**：x 刻度全是非数字文字，且同一轴上有连线的 Line2D。
- **严重度**：suggestion · **误报**：中。月份这类文字是有序的，要排除可识别的有序序列。
- **测试**：
  - 正常：数值横轴。
  - 错误：组名横轴上画了折线。
  - 边界：月份缩写、日期刻度。

### V-009 成品里的实际字号低于规范下限

- **预检 id**：无（不是预检规则，是导出后对成品的观测）· **basis**：visual · **状态**：观测已实现（`rendercore/inspector.py` 的 `observed.text_size` 与 `text_size_verdict()`；看护 `tests/test_rendercore_text_size.py`）。2026-11-23 起接成产物检查项 `checks.text_size`（ADR 0203，Accepted）：下限只取出版规范的 `min_effective_font_size_pt`，两档政策都不是必需项、不拦导出；没有下限时 not_applicable（没被要求检查）、有下限却量不了时 unknown；界面只在失败时说一句（看护另有 `tests/test_export_text_size_e2e.py`）。
- **依据**：
  - FDV 第 24 章，文字大小要在最终尺寸下看（p.291）[原文]。
  - 上下标被排成更小的字：matplotlib 3.11.2 实测，7 pt 的 `$R^2$` 在 PDF 里有一段 4.9 pt 的文字 [推导]。
  - XG 的 `audit_pdf_text.py` 用同一个思路量 PDF 的 `Tf` [二手]；它写死的 5 pt 不引用。
- **适用**：导出的 PDF。预检的 `font-too-small` 按 manifest 的 `fontsize × scale` 判，看不到一段文字内部更小的字；本条量的是成品。
- **检测所需信息**：成品 PDF 的内容流（有，检查器本来就在遍历）；下限（只来自出版规范，中性底没有下限时不判）。
- **检测逻辑**：
  - 每段看得见的文字的有效字号 = `Tf` 字号 × 文字矩阵与累计 CTM（含 Form 的 `/Matrix`）在字高方向的缩放。
  - 找到一段低于下限即 failed。
  - 量到的都够大，但有量不了的段，记 unknown。量不了的段有三种：不画只进文本层的文字；em 不明的 Type 3；矩阵退化。
  - 没有任何可量的文字段：not_applicable。预算耗尽或没有读取器：unknown。
- **严重度**：待定（接成检查时由规范决定是否必需；默认只说明、不拦导出）· **修复**：none。
- **误报风险**：低。量的是字节里的数，不做估计。已知漏报：画成轮廓又不带文本层的字，在内容流里与普通路径分不开，量不到也数不到。
- **测试**：
  - 正常：纯文字、`Tm` 里带字号的写法、缩放后的面板。
  - 边界：旋转文字、`q`/`Q` 恢复字号、`BT` 重置矩阵、下限取等号、容差由调用方给。
  - 错误：有一段小字，同时有量不了的段，仍是 failed。
  - 判不了：不画的文字、非标准 Type 3、退化矩阵、预算耗尽、没有读取器、没有下限。
  - 真 matplotlib：带上下标的图量出 4.9 pt（fonttype 3 与 42）；不带上下标的同一张图量出 7 pt，不报。

### V-010 线条、标记与背景的对比度不够

- **basis**：visual · **状态**：待评估（2026-11-23 登记，先评估误报再决定是否实现）。
- **依据**：
  - WCAG 2.2 SC 1.4.11：读图必需的图形对象与相邻颜色至少 3:1；SC 1.4.3：文字至少 4.5:1。经 KD 转述，[二手]。
  - VAD §10.2.2：文字的亮度对比至少 3:1（p.223）[原文]。
  - WCAG 是网页标准，期刊没有这项规定：本条只作可读性建议，`suggestion` 档，不进期刊判据。
- **适用**：线、散点、柱、填充带这类数据元素与它所在 axes 的背景色。图的背景是透明时，按导出页面的白底算。
- **检测所需信息**：
  - 元素颜色与 alpha：manifest 有。
  - axes 背景色：manifest 有 `facecolor`。
  - 渲染后的实际混色：没有。半透明元素要按 alpha 与背景混合后再算。
- **检测逻辑**：
  - 按 WCAG 的相对亮度公式，算出元素颜色（与背景按 alpha 混合后）和背景色的对比度；数据元素低于 3:1 时报。
  - 网格、参考线、被标为背景的元素不判（G-064 的例外）。
  - 色图映射的元素不判，那归色图规则管。
- **严重度**：suggestion · **修复**：none。
- **误报风险**：中。
  - 有意淡化的背景曲线（例如「其他组」灰线）会被报。
  - 很细的线即使颜色够深也可能看不清，本条判不到。
  - 先在 figurebench 和 compat 语料上量误报率，再决定实现。
- **测试**（实现时）：
  - 正常：黑线配白底。
  - 错误：`#FFFF99` 细线配白底。
  - 边界：alpha 0.2 的深色线、深色背景配浅色线、灰色背景线（例外）、色图散点（不判）、透明背景。
  - 判不了：颜色字段缺失时不出 issue。

#### 机理图绘制时的局部审图（与 V-010 数据预检分开）

- 适用范围为新绘制和续改的原生机理图。`drawsignals` 使用画布上的端型、切线方向和回缩后的杆，`drawink` 从前往后查取样框内的实际图层。数据元素的 V-010 仍待评估。
- 只提示完全被后层不透明填充遮住，或可确定对比度低于 2∶1 的方向标记。实线杆的五个位置须同样有问题。沿用机理图审图的提示阈值，依据为视觉可读性，不用于验证期刊规范。无自动改色或重排，不拦导出。
- 半透明笔画仅在已知不透明纯色底上按 sRGB 合成。不透明渐变底用各通道的极值包住整段亮度范围。局部混色、裁剪、穿线或底色未知时留给看图复核。虚线只查端型，普通排线和高光不查。
- 正常、错误、边界与未知情形见 `tests/test_drawing_signal_ink.py`。自动复核的取舍见 `tests/test_drawing_signal_review.py`。复杂图对照样本见 [储能机理评测](../../scripts/eval/drawing_visibility/README.md)。

### V-011 画出来的东西撞上了（干涉检测接进常规预检）

- **预检 id**：`text-overlap` / `text-over-axes` / `legend-over-data` · **basis**：visual（版面，不是数据语义） ·
  **状态**：已实现（维护者 2026-11-23 裁决「接」；1.0 豁免并在 V-001 那一行）。看护：`tests/test_preflight_interference.py`、
  `web/src/lib/interference.test.ts`、`web/src/lib/validation.test.ts`「干涉检测接进常规检查」。
- **依据**：文字压字、文字压进别的子图、图例盖住数据都是**测得出来的版面缺陷**——读者读不到被压住的那部分 [推导]；
  不涉及科学判断，所以不在 `sciviz_guidance.json` 另起 G 条目。
- **适用**：有引擎 manifest 的矢量面板（位图面板没有几何，不判）；隐藏的面板不判。
- **检测所需信息**（都已有，不加协议字段）：元素 `bbox` 先折进 `clip_bbox`（画出来的部分）；数据的 `geometry`（真画出来的折线 /
  路径）；`editable` 里的 `visible` 与顶层子图的 `position`。
- **检测逻辑**：判据只有 `engine/interference.detect` 一份（MCP 与保留式规范化逐对用的也是它），`preflight.run` 把逐对结果折成聚合项：
  - `text-overlap`：两段文字的布局框在两个方向都咬进 ≥ 0.25 mm（`MIN_OVERLAP_MM`，含等号）。同一图例的条目之间、条目与自己的框不算；
    整体隐藏的图例的条目不算（条目自己仍报 visible）。斜排文字（`text_block.rotation` 不是 90° 的整数倍、没有 `clip_bbox`）
    布局框命中后再按 `text_block` 的有向矩形复核一次（四条边法线上的投影都 ≥ 0.25 mm 才算），**只否决不新增**，
    detail 与文案仍是布局框那组数。主语是两段文字。
  - `text-over-axes`：子图的装饰文字（标题 / 轴标题 / 刻度 / 图例）伸进**另一个顶层子图**的绘图区 ≥ 0.25 mm × 0.25 mm。自己的
    插图、被自己包住的子图、没有 `position` 的次坐标轴 / 寄生轴不算；标注（`text`）不算。主语是那段文字，被压的子图进 `detail.against`。
  - `legend-over-data`：图例框与**同一子图**数据的真实几何相交是「确定」（`detail.certain = true`）。真实几何是 manifest 的
    `geometry`：曲线折线、散点每颗 marker、**误差棒每个点 / 每根误差线段 / 每个帽**、茎叶的茎与 markerline（维护者 2026-11-23
    裁决：误差棒 / 茎叶不再按容器包围盒判，`BBOX_BASIS_ROLES` 清空）；图像的包围盒就是它画出来的矩形（`RECT_BASIS_ROLES`），
    相交也是确定。给不出 geometry 的（超预算 / 超 `MAX_MARKERS`、柱形系列里单根柱的元素、没有路径的 Collection）只有包围盒，
    是「风险」（`certain = false`，文案说「可能」）。两种同一 id、同一档位。
    聚合时确定恒排在风险前（`INTERFERENCE_CERTAIN_RANK`）。figure 级图例不判。主语是图例，被压的数据在 `detail.targets`。
- **图例一侧的取法（与数据出图摆放共用）**（维护者 2026-11-23，与数据出图 tavotto-46 同一口径）：`legend-over-data` 量的是
  图例**真正挡住数据的东西**，不是图例的整块外框。唯一实现 `interference.legend_cover_rects` ↔ `interference.ts`
  `legendCoverRects`，数据出图给图例找位置时复用同一个函数，不另写一份。
  - 框画出来且背景不透明（`frameon` 为真、框可见、背景此刻的有效不透明度 > 0）：用整块图例框（图例默认 zorder 5，
    框确实盖在数据上面）。有效不透明度取 `frame.get_facecolor()` 的 alpha——matplotlib 的 `framealpha` 是**替换**
    颜色里的 alpha，不是相乘，这就是画出来的那个数；`facecolor="none"` 为 0。
  - 无框或背景完全透明：只用每条条目文字（本图例的 `legend_text`）的框，加上每一格示意（色块 / 线段 / marker）的框，
    各外扩 1 个显示像素，不用整块框。
  - 图例和所在坐标区的数据区不相交（放在轴外）：一律不报。
  - 「确定」与「可能」沿用原写法：数据的真实几何（或图像的矩形）压到整块框 / 示意格是确定；只擦到条目文字的框、
    字形本身未必压住的，归「可能」；数据给不出几何、只有包围盒相交的，仍是「可能」。
  - 事实来源：manifest 只读事实 `legend_cover`（`engine/manifest.legend_cover`，legend 元素上；`status`
    闭集 `LEGEND_COVER_STATUSES` = `ok` / `over_budget` / `unavailable`，`opaque` / `face_alpha` / `px_mm` / `handles`）。
    单个图例条目数上限同 `pathgeom.MAX_MARKERS`，整图与 geometry 同一个上限、另一份计数器（同 V-001）；量不了
    （老 manifest 没有这条、`status` 不是 `ok`）退回整块图例框。`detail.legend_basis` 写明用的是 `frame` 还是 `entries`。
  - 测试：有框、线只穿过框内空白（报，确定）；无框、同一摆法（不报）；无框、文字压住线（报，可能）；无框、示意压住线
    （报，确定）；外扩 1 px 的边界；图例在轴外、`clip_on=False` 的线伸过去（不报）；事实量不了时退回整块框。
- **严重度**：沿用 `publication.json` 原有登记——`lab-publication-v1` / `journal-base-v1` 都是 warn，`free-form-v1` 没写、兜底 warn。
  **修复**：`fix: none`（挪图例 / 重排外边距要真实渲染裁决、可能放不下，目标值不唯一，不进 safe_auto；MCP 的
  `tavotto_normalize_figure` 仍是它们的修法）。问题面板归「版面」（`layout`）。
- **误报风险**：
  - 低：`legend-over-data` 的风险档只剩给不出 geometry 的元素；误差棒按真实几何判后，`errorbar_fit`（`loc="best"`）不再报。
    单根柱（`bar` 元素）没有自己的 geometry，图例整个落在一根柱的内部时只说「可能」（压到柱边时柱形系列的 geometry 报确定）。
  - 低：斜排文字有 `text_block` 时按有向矩形复核（45° 长标签不再报，排得太密真叠上的照报）；没有 `text_block`
    （wrap / usetex / 排不出的文字）或带 `clip_bbox` 的斜排文字仍按布局框判，可能多报。`text-over-axes` 不做这层复核。
  - 低：其余写法（`loc="best"`、inset、色条、90° 竖排标签）在真 worker 上不报。
- **两侧同源**：`engine/interference.detect` ↔ `web/src/lib/interference.ts` `detectInterference`（逐行移植，数值格式化与取整按
  Python 的取偶规则 `pyFixed` / `pyRound`）；`preflight._check_panel_interference` ↔ `preflight.ts` `checkPanelInterference`。
  golden：`tests/golden/interference_vectors.json`（逐对）与 `preflight_vectors.json` 的 `interference-*`（聚合）。
- **不重复报**：Python 侧 `preflight.run` 的 `with_interference` 默认关（生产调用方——规范化 / 按规范修图事务、改图验收、
  MCP 桥，含已发布插件里不带参数调 `run()` 的旧桥——都已逐对调 `detect`）；golden 生成器与对拍用例显式开，与 TS `runSpec` 同一份输出。
  MCP 桥另按 id 滤掉聚合项（`bridge._without_interference`），对外仍是逐对清单。
- **测试**：
  - 正常：FigureBench `line_two_series` / `cjk_labels` / `log_decay` / `heatmap_colorbar` / `grouped_bars` 不报；
    `loc="best"`、inset、色条不报；90° 竖排与 45° 斜排的长标签不报；`errorbar_fit` 与「图例只落在误差棒包围盒里的空白处」不报。
  - 错误：横排长刻度标签互相重叠；图例压住一根误差线段（点在框外）判「确定」；排得太密的 45° 标签墨迹叠上；`loc="center"` 的图例压住两条线（确定）；`multi_panel`（没有 tight_layout，右列的 y 轴标题与刻度
    画进了左列子图框里，肉眼可见）报恰好那 4 段文字。
  - 边界：恰好 0.25 mm（含等号）、差一点、贴边；clip 折叠；单点 / 闭合回边 / 水平线段的路径；同图例家族；隐藏图例的条目；
    恰好落在一半上的取整（1.25 → "1.2"）。
  - 判不了：bbox 读不懂（布尔、字符串）的元素不参与；图幅读不出来什么都不报；只有包围盒时只说「可能」、不冒充确定。

### V-012 图例项的示意与它代表的数据画得不一样

- **预检 id**：`legend-style-mismatch`（只此一份；#2342 合入，规格全文以 `docs/rules/backend/profiles-and-preflight.md`
  的 `legend-style-mismatch` 一条为准，这里不另写一套）· **basis**：encoding · **状态**：已实现。
- **来源证据**（ADR 0219 §一「第 1 期验收：外观相同，不代表来源相同」）：只有创建图例时实际传入的 artist
  （`figcapture.install_legend_capture` 捕获，`legendmodel.bind_verified_sources` 按对象身份对上同一坐标轴里已画的系列）才算确证；
  0034 的 `legend_entry.source_gid` / `follow_source` 按样式指纹、标签或位置猜，**不是**来源证据。twinx 合并图例里另一根轴的线不算确证。
- **关系层怎么用它**：`engine/figrelations` 不另判、不另出发现——确证的项写一条 `certain` 的 `legend_entry->series` 关系
  （`basis: captured`，`check` = `consistent` / `mismatch` / `unchecked`，取自 `legendmodel.legend_style_compared`）；
  没确证的项不建关系、只登记实体。事实块的不一致行是 main 的 `figure_facts.legend_mismatch_facts`，关系层只补否定句，
  且只对真比过的项说（全部比过 →「都对得上」；部分 →「已核对的 N 项未见不一致，其余 M 项未能确认来源」；有不一致 / 截断 / 一项没比过 → 不说）。
- **修复**：`fix: none`，修法（`handle_*` 或 `binding = follow_source`）交给改图助手。第 1 期分支里做过的单项按钮「让图例跟随曲线」
  未接入，等维护者看过界面再定。
- **测试**：`tests/test_legend_style_mismatch.py`（真 worker，含 ADR 验收三例 + 维护者绿色 Blank）、golden `legend-style-*`；
  关系层读它的部分在 `tests/test_figure_relations.py`（确证 → certain、代理 → 无关系、否定句只说比过的）。

### V-013 误差线的颜色是另一个系列的颜色

- **预检 id**：`errorbar-color-mismatch` · **basis**：encoding · **状态**：已实现（ADR 0219 第 1 期）。看护：`tests/test_figure_relations.py`（真 worker）、golden `relation-errorbar-*`。
- **依据**：误差线跟着它的数据系列走；它着了**另一个**系列的颜色，读者会把不确定度归到那个系列 [推导]。
- **适用**：同一子图里的误差棒（`ErrorbarContainer`）。
- **两档把握**：
  - `certain`：同一个 `ErrorbarContainer` 里有数据线（`fmt` 不是 `none`）——误差线与它的系列由 matplotlib 自己给出；
  - `inferred`：`fmt="none"` 的误差棒，误差线中点与同一子图里唯一一条折线 / 散点的数据点逐点重合（只给助手）。
- **检测逻辑**：误差线（竖线 / 横线）的颜色不同于自己系列的颜色、却等于同一子图里另一个系列的颜色时报。
- **不报**：与自己系列同色；中性灰 / 黑（R = G = B）；误差线里不止一种颜色；同一子图里没有别的系列与它同色。
- **严重度**：suggestion · **修复**：none（该以哪边为准由作者定，交给助手方案）。问题面板归 `color`。
- **误差代表什么（V-004）**：同一份关系事实里记图中文字有没有写明 SD / SEM / CI（`inferred`：读文字得来）；**不出 issue**，只作为事实给助手
  （「图中没写误差线代表什么」，不猜）。全称（standard deviation / standard error / confidence interval / 标准差 / 标准误 / 置信区间）
  单独出现就算；缩写 SD / SEM / s.d. / std 只在同一段文字里还有误差语境（±、error、mean、n =、误差、均值 / 平均）时才算，
  CI 只认带百分数的「95% CI」——「SEM image」（扫描电镜）、「SD card」、裸「CI」都不算写明了。
  脚本图目前没有「需要你确认」那块界面（只有数据出图有），第 1 期不新造。
- **测试**：正常：`errorbar(..., ecolor` 与线同色 / 黑色）；错误：`ecolor` 等于另一条曲线的色（certain）；
  边界：`fmt="none"` 叠在另一条线上（inferred）；判不了：认关系出错 → `relations.status = unknown`，不出 issue。

### V-014 同一条件在不同子图里换了颜色或标记

- **预检 id**：`condition-style-mismatch` · **basis**：visual · **状态**：关系与发现已实现、只给改图助手（ADR 0219 第 1 期）；
  预检折叠路径与文案已就位，但 worker 目前只产出 `inferred`，所以**不进问题面板**。看护：`tests/test_figure_relations.py`、golden `relation-condition-*`。
- **依据**：组图里同一个条件（同一个图例标签）在各子图应保持同一种编码，否则读者要逐图重新对照 [推导；FDV 第 19 章色彩一致性]。
- **适用**：≥ 2 个顶层子图（孪生轴算同一个子图）。
- **两档把握**：一律 `inferred`。两边系列各自的 `label`（artist 属性）逐字相同是文字上的对应，不是 matplotlib 给的对应——
  同名不代表同一条件来源（各子图的「Control」可能是不同实验的对照组，作者有意换色）；按 ADR 0219「认不准就不认」不进问题面板。
  有独立来源证据（例如数据出图配方里的条件列）时再议升档。
- **检测逻辑**：同一标签在每个子图里恰好一个系列、出现在 ≥ 2 个子图；比主色（线色 / 面色）与标记形状，不同就报，主语是后出现的那个子图里的系列。
- **不报**：只有一个子图；标签只出现一次；同一子图里同名多条（认不准）；色图映射的系列（多种面色、带 `cmap` 数组）。
- **严重度**：suggestion · **修复**：none（以哪边为准由作者定）。问题面板归 `color`。
- **测试**：正常：两子图同名同色；错误：同名换色、同名换标记；边界：只出现一次、色图散点、孪生轴。

### V-015 色标范围截掉了数据，色条却没有延伸箭头

- **预检 id**：`colorbar-range-clipped` · **basis**：encoding · **状态**：已实现（ADR 0219 第 2 期）。看护：`tests/test_figure_relations.py`、golden `relation-colorbar-*`。
- **依据**：超出色标范围的值画成端点颜色，与恰好等于端点的值分不开；`extend` 箭头是 Matplotlib 表示「两端外还有数据」的标准写法 [推导；Matplotlib colorbar `extend` 文档]。
- **两档把握**：`certain`——色条与数据的对应是 `Colorbar.mappable`，越界比例直接从 mappable 的数组与规范化上下界算出。
- **检测逻辑**：数组里有限值（对数色标只算正值）落在 `[vmin, vmax]` 之外（容差 = 跨度的千分之一）的比例 ≥ 千分之一，且**那一侧**没有 `extend` 箭头；
  按侧判，因为看不出范围是不是作者有意设的。主语是色条，另一方是它映射的图元。
- **不报**：那一侧有 `extend`；自动范围 / 范围比数据宽；越界不到千分之一（零星坏点）。有数据在外但那一侧画了箭头的，关系记 `extended`（事实块与 `consistent` 一样算「交代清楚了」）。**不比**（关系记 `unchecked`）：等高线（数组是等级）、`BoundaryNorm` / `NoNorm`、RGB 图、读不出上下界、超过 400 万个值。
- **严重度**：suggestion（ADR 0219 §二 的表；与 V-013 同样先低档，升 warn 前过埋缺陷图集评测）· **修复**：none（放宽范围还是加箭头由作者定；事实块里两种改法都给，建议的 `extend` 并上已有的那一侧）。问题面板归 `color`。
- **测试**：正常：自动范围、范围比数据宽、`extend` 盖住；错误：单侧、两侧截；边界：只盖一侧、对数色标、等高线 / BoundaryNorm 不比。
- **同名色条范围不一**（`colorbar-range-differs`）：色条标签逐字相同、上下界不同 → `inferred`，只给改图助手（同名不一定是同一个量）。

### V-016 双坐标轴的着色是另一根轴上数据的颜色

- **预检 id**：`twin-axis-color-mismatch` · **basis**：encoding · **状态**：已实现（ADR 0219 第 2 期）。看护：`tests/test_figure_relations.py`、golden `relation-twin-*`。
- **依据**：双轴图常把轴标签 / 刻度字着成它那条数据的颜色来指明归属；着错了，读者会把那条数据对到这根轴的刻度上读数 [推导；G-041 双轴的读数风险]。
- **两档把握**：`certain`——系列画在哪根轴上是 `artist.axes`，孪生关系是 Matplotlib 的 `_twinned_axes`。关系 `series->axis` 另作中性事实给助手（「右轴：B」）。
- **检测逻辑**：孪生簇里一根轴自己的那一维（twinx 看 y、twiny 看 x）的标签或刻度字着了**同一种**非中性色，这颜色不是本轴系列的颜色、
  却等于兄弟轴上某个系列的颜色；本轴上的系列须恰好一种颜色。主语是轴标签（只有刻度字着错时是那根轴）。
- **不报**：没着色（黑 / 灰）；着对了；着了一种谁的都不是的颜色；本轴系列多种颜色；簇里只有一根轴有数据。双轴本身不报（G-041 明确不做成规则）。
- **严重度**：suggestion（ADR 0219 §二 的表；升 warn 前过埋缺陷图集评测）· **修复**：none。问题面板归 `color`。
- **测试**：正常：着对 / 不着色 / 着无关色；错误：标签着错、标签 + 刻度着错、只刻度着错（主语是第一个画出来的刻度字）；边界：单轴图不建关系。

### 只给助手的两类（ADR 0219 第 2 期，`inferred`，不出 issue）

- **轴标签单位**（`axis-unit-missing`）：二维数值轴（非类别、非日期、非色条轴）的标签没写单位（末尾括号 / 方括号、「/ 单位」「in 单位」、a.u.），
  且读着不像无量纲量（计数、比例、转化率、吸光度、编号……）时作事实；量级对不对单位不判，**不凭取值落在 [0, 1] 猜归一化**。一张图最多 6 根。
- **子图编号**（`panel-label-inconsistent`）：整张图坐标或轴坐标里的单个字母（可带括号 / 句点）算编号，数据坐标里的不算；≥ 2 个子图、≥ 2 个编号时看
  跳号、重号、顺序与阅读顺序不符（先上后下、先左后右）、大小写 / 括号 / 字号 / 字重不统一。认编号靠文字与位置，所以只给助手；画布编号归一键排版。

### V-017 标注箭头指向坐标范围之外

- **预检 id**：`annotation-target-outside` · **basis**：encoding · **状态**：已实现（ADR 0219 第 3 期）。看护：`tests/test_figure_relations.py`、golden `relation-annotation-*`。
- **依据**：箭头的作用是把文字连到一个数据点上；目标不在坐标范围里，箭头指不到任何数据。Matplotlib 在默认的 `annotation_clip` 下对目标在坐标区外的数据坐标注释**整条不画**——作者写了标注、图上却没有，且不报错 [推导；Matplotlib `Annotation` 文档 `annotation_clip`]。
- **两档把握**：`certain`——目标是 `Annotation.xy`、范围是坐标区，都是 Matplotlib 给的；「画没画」直接用它自己的 `_check_xy`（与 manifest 量框同一处判据）。
- **检测逻辑**：只看有箭头（`arrowprops`）、目标在数据坐标（`xycoords="data"`）、直角坐标轴上的注释。两种（`props` 恰好一个）：
  `hidden`——默认 clip 下目标在坐标区外，整条没画，主语是所在子图（箭头 / 文字的框是上一次的残影，定位不到），箭头记在另一方；
  `outside`——`annotation_clip=False` 画出来了，目标超出坐标区 2% 以上，主语是箭头。同一面板两种都有时并成一条，文案取 `hidden`。
- **不报**：没有箭头的文字注释；目标是别的元素 / 轴分数 / 像素坐标；非直角坐标轴；目标换算不出有限坐标；压在边上 2% 以内（标最后一个点很常见）。独立的 `FancyArrowPatch`（`ax.add_patch`）没有 `Annotation.xy`，不认。
- **严重度**：suggestion（ADR 0219 §二 的表；升 warn 前过埋缺陷图集评测）· **修复**：none（改 xy 还是放宽范围由作者定；事实块给两种改法，以及确要指到范围外时的 `annotation_clip=False`）。问题面板归 `layout`。
- **测试**：正常：指在曲线上、压在边上、无箭头、轴分数坐标；错误：默认 clip 越界（hidden）、`annotation_clip=False` 越界（outside）；边界：坐标区里有图像时越界照报、空白不判。

### V-018 画着数据、刻度是数字的坐标轴没有标题

- **预检 id**：`axis-label-missing` · **basis**：visual · **状态**：已实现（#2861）。看护：`tests/test_preflight_axis_label_missing.py`、golden `axis-label-missing-*`。
- **依据**：数值轴的标题写明量和单位，不让读者猜 [原文；FDV ch.22，G-032]。数据出图的多系列图在没有共同量名 / 单位时纵轴标题留空（每条线叫什么在图例里），读者看到的就是一根没有名字的数值轴。
- **主语**：一个坐标轴的一个方向（某个 axes 的 x 或 y）。事实只读 manifest：`<axes>.xlabel` / `<axes>.ylabel` 这两个 `axis_label` 元素（文字为空的标题 manifest 不登记，所以「没有这个元素」就是没有标题）、`<axes>.[xy]ticklabels_*` 的刻度文字、`autoscale.peers`。
- **检测逻辑**：这个 axes 下有画出来的数据元素（`line` / `scatter` / `bar_series` / `errorbar`），不是内嵌小图（`inset_of`），这一方向画出来的刻度文字**全是数字**（至少两个；普通数、负号 U+2212、千分位、百分号、科学计数、对数轴的 `10^n`），且不是年份（四位、1800–2199）；
  共享这一方向范围的轴（`peers`）合成一组，组里没有任何一根有标题，才在组里排第一的那根上报一次。x 与 y 各判各的，y 先于 x。
- **不报**：类别名 / 日期 / 年份刻度（G-032 的例外）；隐藏了刻度文字的轴（共享轴里面的格子）；只画图像 / 色条的轴；刻度文字缺席（判不了，不冒充判过）。
- **严重度**：suggestion · **修复**：none（量名与单位只有作者知道，Tavotto 不替用户起标题）。旧项目存下的规范快照没登记这个 id 时也按 suggestion（`UNREGISTERED_SEVERITY`，两侧同源）。
- **测试**：正常：有标题、类别轴、年份轴、共享轴只在一格写标题；错误：纵轴 / 横轴缺标题、多系列无共同量名；边界：隐藏刻度、内嵌小图、只有一个刻度文字；判不了：没有刻度文字。外加数据出图模板按 growth.csv 配方的真 worker 用例，以及模板生成图集的「不新增报警」扫描。

### 只给助手的两类（ADR 0219 第 3 期，`inferred`，不出 issue）

- **标注箭头指向空白**（`annotation-target-blank`）：只问头在目标那端的箭头（`->`、`-|>`、`simple`、`fancy`、`wedge`、只给 `facecolor` / `shrink` 的默认样式）；
  无头 / 双头 / 括号样式（`-`、`<->`、`|-|`、`]-[`）是标尺、显著性横线，不问。目标点（像素）到坐标区里画出来的东西——线（按线段）、散点（减去标记半径）、
  柱与形状（在里面算 0）、填充、别的文字——的最近距离超过坐标区短边的 8%（且 ≥ 12 px）、目标又不贴坐标区边时作事实。坐标区里有图像 / 网格 / 等值线 /
  PatchCollection 这类量不了的东西就不判（整片都可能是数据）。最近的系列明显比第二近的近（≤ 短边 3%、且不到第二近的一半）时另记推断关系 `annotation->target`。
- **显著性标记错位**（`significance-marker-misplaced`）：`*`–`****`、`ns` / `n.s.`、`p < 0.05` 这类文字，正下方 1.5 个字高内**恰好一条**显著性横线
  （无图例标签的 2 点水平线、4 点倒 U 括号、或无头 / 括号样式的水平注释箭头）才配对；配不上 / 有歧义不说。两种：`off_group`——坐标区里有 ≥ 2 根竖直柱时，
  横线有一端没落在任何一根柱上（容差为柱宽的 10%）；`below_line`——文字中心低于横线 0.25 个字高以上（如 `va="top"` 挂在横线下）。两端落在同一根柱上的是柱顶的帽，
  不是比较横线。箱线图 / 小提琴图 / 散点的「组」认不准，只看 `below_line`。位置按锚点与对齐方式推，不量字形。端点落在柱上的另记推断关系 `significance->groups`（带 `side`）。

### 只给助手的一类：数据本身的含义（ADR 0219 第 4 期，不出 issue、不进预检、不进 manifest）

- **事实块段**：「数据含义」——每条画出来的系列的 x / y 变量名、单位、点数、是否经脚本变换；只有改图助手的方案请求（含助手方案的批注重改）有，排在关系段之后、版面事实之前，额度不够先省它。看护：`tests/test_data_meaning.py`。
- **依据只有运行时实据**：画图调用（`plot` / `scatter` / `errorbar` / `bar` / `barh` / `fill_between` / `fill_betweenx`）实际收到的 pandas `Series.name`、xarray `DataArray.name` 与 `attrs["units"]`、`data=` 形式的列名字符串；不读脚本文本。
  名字能解析成数字或日期（无表头的整数列名、时间点 / 剂量当列名的宽表）一律丢弃，每名截 40 字、每图至多 24 条系列；单位取名字末尾的 `(…)` / `[…]`。
- **是否经脚本变换**：被画的那一列的名字恰是脚本经 pandas 读入（`read_csv` / `read_excel` / `read_table`）的某张表的列、长度相同，逐值比读入时留下的摘要：相同 = 与文件里该列一致；不同 = 经脚本变换过；否则不说。
  **不凭取值落在 [0, 1] 猜归一化**（见下「不做成规则的条目」）；样本量 n、分组含义认不准，不认。
- **不报**：名字认不出、没有对应的表、长度不同。因为不是 issue，没有严重度、没有修复、不进 `ISSUE_CHECKS`。

## 评测方法：人为埋缺陷的图集（2026-11-23 立，思路借自 ARS）

每条 V 规则在升级严重度、或从「待评估」进入实现之前，都要在一批已知答案的图上量过召回率和误报率。不能只靠手写的正例反例。

- **图集**：在真实科研图结构上，每次只埋一个已知缺陷，例如：
  - 对数轴上混入 0；
  - 用 ylim 截掉柱底；
  - 浅黄细线配白底；
  - 小倍数用不同的 y 范围。
  同时保留同一批图的「干净版」。
  - 来源：figurebench、compat 语料，加上按需新写的夹具。
  - 与 FigureBench 一样，夹具目录逐字节不变，在临时副本里运行。
- **口径**：
  - 召回率 = 埋了缺陷且被报的 / 埋了缺陷的；
  - 误报率 = 干净版被报的 / 干净版总数。
  - 量不了（status 不是 `ok`）的单独计数，不算进分子，也不算进分母。
- **留出集**：调规则时只看开发集。另留一份调规则时不看的留出集，用来报最终的数，避免对着答案调参。
- **门槛**：误报率的上限按 basis 定，在规则的规格里写明。V-010 先跑这一套，再决定是否实现。
- **不做**：不用多模态模型看图打分代替这套确定性评测。

## 不做成规则的条目

依据与理由见 `sciviz_guidance.json` 中 `basis: taste` 的条目（G-042 至 G-051），以及 G-041（双 y 轴）。
另外三条明确不做：
- 「图上必须标 n」：三本书都没有这条。
- 任何 pt 字号阈值：只来自期刊。
- 凭 y 落在 [0, 1] 就猜「做过归一化」：伪规则。

XG（来源登记见 `sources.md`）里另有几样明确不做成规则：
- 面板重复、缺对照、「一张图一个结论」：见 G-058（`basis: taste`）。
- 按源码里有没有 `dropna`、`sample`、随机数来猜数据被丢或被伪造（XG 的 `validate_figure.py`）：判的是脚本文字，不是数据，改个写法就绕过，也会冤枉正常脚本。
- 行内三四张图必须等宽：版面选择，不是对错。
