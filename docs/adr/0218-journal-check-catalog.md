# ADR 0218：期刊规范检查项清单——固定词表、来源事实挂靠、出版社模板层

日期：2026-11-28 · 状态：**Proposed（只定契约与分期；维护者 2026-11-28 对 §一–§四「都按建议」）**
**1.0 收敛纪律：维护者 2026-11-28 15:20 给豁免（「豁免」），登记在 `docs/1.0-release-readiness.md` §1.8。§九 第 2 期起把 v2 数值接进已有求值器，属于判据路径改动，仍须维护者对每个 PR 当面点头。**
相关：[0155 期刊标准库](0155-journal-catalog.md)（v1 覆盖、出处、「需要你确认」，§14 v2 折叠）、[0216 投稿核对](0216-submission-check.md)（一键改要结构化数值）、
[0213 期刊线索](0213-journal-contributions.md)、[0029 Style / Spec 与规范快照](0029-style-spec-profiles.md)；
`services/journal_catalog/FACTS-V2.md`、`src/tavotto/engine/journalfacts_fold.py`、`src/tavotto/engine/preflight.py` / `web/src/lib/preflight.ts`。

## 问题

v2 期刊目录到 rev26（2026-11-28）已有 1,024 本刊、22,807 条带原文与截图、双模型盲判过的来源事实，但软件能用上的很少：

- **能进预检或「需要你确认」的不到 20%。** 引擎只认 `FOLDABLE` 三条（`raster_dpi` gte dpi、`min_line_width` gte pt、`font_family` in）和 `CONFIRM_UNITS` 六个主语。
- **两边词汇漂移。** 4,083 条栏宽数据用 `figure_width`，引擎只认 `width`；数据有 `stage=accepted`，引擎 `_STAGE` 只有 submission / production / any。
- **词表随来源增长。** 主语已有 62 种，条件键 16 种，其中 `artifact_type` 有 32 种取值；每接一批刊就多出新说法，要新的口径裁决，还要撤回、重判。
- **已有的求值器喂不到数据。** 栏宽（`page_columns` / `widths_mm`）与字号上下限（`min_effective_font_size_pt` / `max_font_size_pt`）都有前后端求值器，但 v2 的 `width` / `font_size` 只进「需要你确认」。带条件的事实（按栏、按文字角色、按图类）一律不折。
- **重复维护。** 96% 的事实（21,856 条）落在 298 个「同一出版社内、引文与结构化字段逐字相同」的簇里；跨出版社的簇为 0。

根因：采集以「把期刊原文翻成数据」为目标，**没有先固定 Tavotto 能检查什么**。所以数据词表没有边界，也不和引擎共享。

## 决定

### 一、固定的检查项清单（维护者 2026-11-28「都按建议」）

检查项是**软件侧的能力单位**，由 Tavotto 能测什么定义，不由来源文本定义。首版 19 项，分三档：

| 档 | 检查项（`tck:`） | 对象维度 | 现状 |
| --- | --- | --- | --- |
| A：已有求值器，只差接数据 | `width_final` | `column` | `page_columns` / `widths_mm` 已判 |
| | `font_size_min`、`font_size_max` | `text_role`（other_text / script） | 已判，v2 只进确认 |
| | `raster_dpi_min`（不分图类的那一档） | `image_origin` | 已判 |
| | `line_width_min` | — | 已判，v2 已能折 |
| | `font_family` | — | 已判；v2 只折 required / recommended（#2357，preferred 只进确认） |
| B：数据已有，要新加检查 | `raster_dpi_min` 的 `image_kind` 维度（按图类分判，ADR 0227：求值器先要能认出图类，同 `panel_label` 的先例；维护者 2026-11-30「就按建议」、2026-12-01 起第 5 期落地）、`font_size` 的 `text_role=panel_label`（求值器先要能认出分图标签）、`height_max`、`width_min`（画布 / 像素下限）、`file_format`、`color_mode`、`file_size_max`、`font_embedding`、`panel_label_style` | 各自 | 只展示或只列名单 |
| C：只给人看 | `packaging`、`file_naming`、`caption_rules`、`figure_count_max`、`package_size_max`、`text_only` | — | 文字 |

清单只能经 ADR 修订：新增或删除检查项，或者改单位。

### 二、条件取值闭集与绑定强度

借 FHIR binding strength 的两档：

- **required**（取值只能来自值集）：`column`（single / one_half / double）、`text_role`（panel_label / other_text / script，script 对齐 v1 的 `min_script_font_size_pt`）、`image_kind`（photo / line_art / combination …，由现有 `artifact_type` 的 32 种写法归并）、`image_origin`（scanned / digital）、`image_representation`（vector / bitmap，维护者 2026-11-30 13:02 裁决「加这个维度」：来源里按矢量 / 位图分写的要求不再只进 condition_text）、`stage`。
- **extensible**（值集能覆盖就必须用，覆盖不了才照原文写）：`article_type`。

值集之外的说法不新增键，写进 `condition_text`，由引擎当作「带条件、判不了」处理。这条沿用现行纪律。

### 三、阶段

引擎侧把 v2 的 `accepted` 并入现有 `production` 档（维护者 2026-11-28）。v2 数据里的 `accepted` 不改。

v2 的 `revision`（返修）也进预检（维护者 2026-11-30 13:02 裁决「进预检」），和 accepted 一样在第 2 期做，属于判据改动、那个 PR 仍要维护者当面点头；归哪一档在那个 PR 里定。v2 数据里的 `revision` 不改。第 2 期第一个 PR 定为归 `production`：rev27 里 revision 的事实全是文字说明，归哪档都不改变现有判定；按「目标是录用」（ADR 0155），返修稿按终稿标准。accepted 并入后 rev27 多出 15 刊的 `min_raster_dpi`，没有刊丢掉判据。

### 四、一份定义，两边生成

- **定义文件**：`src/tavotto/profiles/check_catalog.yaml`，用 LinkML 写，放在主仓库，不含任何期刊数据。每个检查项写明：
  - 单位、允许的比较关系（如 `width` 允许 `interval`，给 1.5 栏用）；
  - 对象维度、条件值集及其绑定强度、阶段档；
  - **折叠语气集**：哪些 strength 能折进预检、哪些只进 advice 或确认。例如 font_family 只折 required / recommended（#2357）。
- **生成物**：Python 侧 `engine/check_catalog.py`，前端 `web/src/lib/checkCatalog.ts`。
  - 文件头写明「生成物，勿手改，源 = profiles/check_catalog.yaml」，并登记进 AGENTS.md 的严格同源对。
  - 引擎的 `FOLDABLE`、`CONFIRM_UNITS`、`CONFIRM_RELATIONS`、`_STAGE`、各折叠语气集改由生成物提供，不再手写。
  - LinkML 只作开发依赖：生成物提交进仓库，运行时不 import linkml。yaml 是否随 wheel 分发，在第 1 期确认。
- **CI 守卫**：
  - 生成物与定义不一致即判红；
  - 新旧定义做破坏性变更比较，删项、改单位、收窄值集须带 ADR 修订号才放行（思路借 Buf breaking）。
- 期刊数据仓库按版本号引用这份定义，签发工具 `publish_facts_v2.py` 用它校验。

### 五、证据层与检查项层

- **证据层不动**：现有来源事实（引文、截图、盲判记录）原样保留，签发契约不变。
- **挂靠表**：每种来源 subject 挂到检查项上，格式为 SSSOM。谓词用 `skos:exactMatch` / `narrowMatch` / `broadMatch` / `relatedMatch`，挂不上的写 `noMatch`。挂靠表放在期刊数据仓库。首版草稿 67 行，覆盖全部 62 种 subject，只有 1 种为 noMatch。
- **检查项层**由证据层加挂靠表**机械推导**，不手改。推导规则本身经两位盲判复核一次。
- **新说法先挂靠**：挂不上的进扩展池，不直接进词表；扩展池按季度评审，决定转正或并入（借 XBRL anchoring）。

### 六、出版社模板层（只在建库侧）

- 结构照 CSL `journals` 仓库：每个出版社一份模板、一张刊表、一张整条替换的覆盖表、一张跳过表。刊级只记相对模板的差分，完整内容由展开器生成。
  - 第 3 期实施时改为一个出版社可以有几份模板（2026-12-24）：同一出版社内本来就有几套不同的投稿说明，只留一份会让刊级差分多出约 1.5 倍。其余三张表不变。
- 同一出版社内，事实的 quote 与结构化字段逐字相同即归入同一份模板。继承来的值标明来自模板，各刊快照仍逐刊比对。
- **发给客户端的刊包格式不变**，仍是每刊展开后的完整内容，所以 0.21.x 及更早的客户端不受影响。
- 展开语义是按检查项整条替换，不做深合并，免得拼出原文没有的规则。

### 七、每刊每项的状态与回归样例

- 每刊每项五态：写了可查 / 写了不可查 / 没写（`not_stated`）/ 继承模板 / 冲突待裁。
- 覆盖度报告就是「刊 × 检查项 × 状态」表，每次签发都重出。
- 每个 A、B 档检查项配三类样例图：应通过、应报警、不适用。用 pytest 参数化跑，改定义或改求值器时都跑（借 W3C ACT Rules 的用例清单格式）。

### 八、表达纪律

- 现行纪律不变（0155 / 0216）：语气照原文；「符合」只给引擎真判过的；带条件或判不了的进「需要你确认」。
- 状态「写了不可查」是正式结论，不算缺口，界面不暗示「已全部核对」。

### 九、分期

1. **定义与生成，不改判据。** 写 `check_catalog.yaml` 和生成物；`FOLDABLE` / `CONFIRM_UNITS` / `CONFIRM_RELATIONS` / `_STAGE` / 折叠语气集改为读生成物，取值与现在逐字相同，golden 向量（含 `font-family-preferred-is-listed-not-folded`）不变；加上 CI 守卫。数据侧同时定稿挂靠表，出覆盖度报告。
   - 实施记录（2026-11-30）：yaml 里「一串取值」写成空格分隔的字符串、嵌套写成对象（LinkML 的注解值只收标量或对象，已用 `linkml-lint --validate` 校验通过）；生成器 `scripts/gen_check_catalog.py` 自己写、输出纯字面量（不用 LinkML 自带的 gen-python，它的产物运行时要 linkml_runtime）；读 yaml 用 PyYAML，只进 `dev` extra；yaml 与锁文件随 `profiles/` 进 wheel，但运行时不读，只当出处。签发工具按版本号校验不在本期。
2. **A 档接数据（判据改动，逐 PR 当面点头）。**
   - 带 `column` 的 `width` 折进栏宽判定；
   - 带 `text_role=other_text` 的 `font_size` 折进字号上下限，**沿用 v1 的 `QUALIFIER_DIRECTION` 与 advice 规则**：只有 required 是硬判据；recommended / typical 只进 advice 或确认，不因换成 v2 数据就从「不判」变成报警（例：Nature「should be 7 pt」）；
   - 折进预检的规则继续带 `fact_id`，并保留原条件（column / text_role），让投稿核对的一键改能从「已判」一侧找回原始事实与目标值；
   - `accepted` 并入 production；
   - `raster_dpi` 按 `image_kind` 分判。
   - 每项配三类样例。
3. **出版社模板层。** 建库侧展开器、刊表与覆盖表；签发产物与第 2 期前逐字节相同，作为回归。
   - 实施记录（2026-12-24）：工具与数据都在期刊数据仓库（`tools/catalog/publisher_templates.py`、`templates/`），主仓库没有代码改动。
     - 数据已经到 rev33，回归基准改用线上 rev33：3,178 个刊包逐字节相同，两份索引的签名内容相同。39,470 条事实里 30,734 条直接来自模板。
     - 整条替换以检查项为单位；一条事实会同时落两个检查项的（宽与高、字号上下限、格式与字体嵌入、打包与命名）并成一组同进同退，避免拼出原文没有的规则。
     - 继承来的事实仍须有该刊自己的复核出处，签发工具照旧逐刊核对引文与证据；只改模板条文、不补证据，签发会被拒。
4. **B 档逐项**：每项一个 PR，先补求值器，再接数据。
   - 第一项 `file_format` （2026-12-25，维护者 Desk 卡 c-39af5b710d 同意）：
     - **改之前**：导出对话框已按期刊提示格式（`lib/journalExport`：默认勾选换成期刊列出的同类格式，没列出的加圆点和一句气泡），但只读 v1 的 `info.formats_raw`。
       v2 的格式事实没有接上，而且 `fold()` 丢掉 `permitted` 语气，「也接受」的格式整条看不见。
     - **判的是什么**：主语是「这次导出选的格式」，不是文档。所以只在导出对话框与投稿核对里出现，不进问题面板，也不进 `preflight` 两侧求值器。
     - **三种结果**：已列出 / 只对部分图列出（名单带图类等条件）/ 未列出。不设「不符合」：期刊没列出不等于不收。
       只有「已列出」在投稿核对里算通过，其余两种留在「需要你确认」。
     - **怎样算列出**：v1 与 v2 的名单取并集，两边都没有才说「未列出」。必须 / 建议 / 偏好 / 允许 / 未说明都算列出；「举例」「通常」不算。
       图文摘要、封面、视频等非插图对象的名单不算；原文写了「任何常见格式均可」的刊不说「未列出」。名单只用于提示与默认勾选，不折成预检规则；原文照旧在「需要你确认」里逐条看。
     - **格式名归一**：`Encapsulated PostScript`、`.tif`、`EPS (.eps)` 等写法归到本应用能导的五种；JPEG、Office 等导不出的不进判断，原文照旧能看到。
     - **不改**：格式照样能勾、不阻断导出；默认勾选只换同类（先换成全都列出的，没有才用只对部分图列出的），只列了 EPS 时仍默认 PDF；签名刊包格式不变。
     - **落点**：归一与合并在 `journalfacts_fold.format_lists`，随 `/api/journal-facts/preflight` 的 `formats` 下发，存进绑定的 `journalFormats`（离线可读）；投稿核对按单条名单判。
     - **以后再做**：按图类精确判（矢量图 / 照片各看各的名单），要等签发侧给格式事实补上 `image_representation`；JPEG 导出是另一项功能。
   - 第二项 `height_max`（2026-12-25，维护者 Desk 卡 c-d72e99f924 同意，一键排版另提一个 PR）：
     - **为什么先做它**：数字明确、画布高度现成可量，用户也改得动。`color_mode` 往后放：应用只导 RGB，要 CMYK 的刊判出来也改不了。
     - **现状**：页宽已按期刊判，页高没有任何判据；v1 的 `info.max_height_mm` 只展示；一键排版用固定的 240 mm 当页高上限。
     - **覆盖**（rev36 实测）：1,884 本可判。其中 1,107 本是「小开本不高于 195、大开本不高于 234」两档，其余多为不带条件的单一上限。
     - **判的是什么**：画布高度（mm）是否超过上限，容差与页宽相同。与页宽同处出现：问题面板、导出前检查、投稿核对。只提醒，不拦导出。
     - **怎样取上限**：只取比较为「不高于 / 小于」、单位能换算成 mm 的事实（`figure_height`，以及 `figure_depth` 的 pt）。
       图文摘要、封面、目录图、视频等非插图对象不算；「通常」「举例」不算；同一本刊有几个不带条件的上限时取最大的，宁可少报。
       按图类、按栏等其它条件的约 80 本不判，留在「需要你确认」。
     - **大小开本**：数据不知道某本刊是哪种开本，按画布宽度认：页宽等于小开本栏宽（119 mm）用 195，否则用 234。
     - **含图注的上限**（347 本，原文写明高度包括图注）：超过上限照样提醒；没超过不说「符合」，因为图注占多高量不到。
     - **语气**：沿用现行规则，必须 / 未说明当判据，建议只给建议性提示；具体对应写进 `check_catalog.yaml`，由生成物提供。
     - **一键排版**：期刊上限比 240 mm 小时改用期刊的上限；没有期刊上限时不变。单独一个 PR。
     - **单图画布与原图导出**：导出的是图本身，按图的导出尺寸（含裁剪与留白）判，问题挂在那张图上；不拿文档里留着的页面高。投稿核对存的是整页，按页面高判。
     - **落点**：折成三条标量规则路径 `max_height_mm` / `max_height_small_mm` / `max_height_large_mm`；建议语气的不抬级，检查留在 suggestion。
       投稿核对由开源侧直接判，不发给闭源组件。「多数期刊」「全页图」等文字条件不当无条件看，只认大小开本与含图注两种；这两种说法之外还带别的限制（如「整页图，含图注」）也不折，留给用户确认。
     - **同源**：折叠在 `journalfacts_fold`，判据在 `preflight.py` ↔ `preflight.ts`，golden 向量两边共用；签名刊包格式不变。
   - 第三项 `color_mode`（2026-12-25）：
     - **能做什么、不能做什么**：画布导出是 RGB，没有 CMYK / 灰度导出，这次也不做。所以只做两件事：收 RGB 的刊说「符合」；只要 CMYK 的刊在原有那一行行尾写明「导出为 RGB，需另行转换」，仍留在「需要你确认」。不进导出对话框、问题面板和预检，不拦导出，无一键改。
     - **归类**：整刊合起来判（`journalfacts_fold.color_modes`），新旧目录的要求放在一起。收 RGB 且没有任何一条「只要 CMYK」→ 符合；只要 CMYK 且没有任何一条收 RGB → 提示。「CMYK 也可以」不算只要 CMYK。
     - **印刷版**：CMYK 要求本身限定印刷版（或在线版 RGB、印刷版 CMYK 分开写明）时，「想要什么」写「印刷版 CMYK」；只把印刷效果当理由的仍按整刊要求说。
     - **不判**：互相矛盾（含「不会转换就交 RGB」这类有条件收 RGB）、只限某类图（照片、线稿、半色调等）、只说灰度、整刊要求灰度、CMYK 只是退路、纯文字。
     - **量不到的前提**：静态 PDF 素材原样嵌进页面、保留自身色彩空间。画布里有它又存成 PDF 时，既不说「符合」，也不写 CMYK 那句；位图产物一定是 RGB，两样都照常说。投稿核对只按画布导出，不走原件复制。
     - **覆盖**（rev36 实测，2,183 本有色彩模式事实）：符合 1,462 本，CMYK 提示 454 本（必须 / 未说明 204），印刷版提示 10 本，不判 257 本。
     - **不存进绑定**：投稿核对每次向后端取要求表，归类随行下发（`color_mode`），不需要离线可读字段；不发给闭源组件。

### 十、不做

- 不引入策略引擎（OPA / Cedar 等）：规则是「阈值 + 条件」的参数表，不是逻辑程序。
- 不追求全部事实可执行：「写了不可查」是正式状态。
- 不改刊包与签名索引的格式。
- 不在采集流程里引入直连外部模型 API 的抽取框架；要引入须维护者另行同意（私有数据不外发，第二模型只经 agy）。

## 后果

- 引擎和数据共用一份词表，漂移变成 CI 红灯，不再靠人发现。
- 新刊不再随手加词；覆盖度可量化，能直接回答「某刊缺哪一项」。
- 出版社模板层按 96% 的重复度估算，可把维护量降约一个数量级；刊级差异仍逐刊可见。
- 代价：
  - 第 1 期多一层生成；
  - 第 2 期每项都改判据，要逐项过维护者；
  - 挂靠规则要先经一轮盲判复核。
