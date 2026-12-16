# ADR 0227：位图的图类——照片 / 线条图 / 组合图，按图类判分辨率

日期：2026-11-30 · 状态：**Proposed（维护者 2026-11-30 16:28「做让软件分清照片和线条图的新能力」；16:39 对三处拍板：①「当建议」②「就按建议」③ 豁免「给」）**
相关：[0218 期刊规范检查项清单](0218-journal-check-catalog.md)（`raster_dpi_min` 的 `image_kind` 维度、§九 第 2 期）、[0155 期刊标准库](0155-journal-catalog.md)（v1 `info.dpi_by_kind`、「需要你确认」）、
[0219 图的科研关系层](0219-figure-relations.md)（同在预检上加事实；#2398 改同一批预检文件，先后要对齐）、[0176 拖进画布的素材](0176-canvas-file-intake.md)；
`engine/preflight.py` `_check_panel_raster` ↔ `web/src/lib/preflight.ts`、`web/src/lib/journalExport.ts`（导出分辨率初值）、`engine/journalfacts_dpi.py`（实验性、未接预检）。

## 问题

期刊常按图类写分辨率：线条图 600 / 1000 / 1200 dpi，照片 300 dpi。软件分不出一张位图是哪类，所以：

- **预检只按一个数判。** `_check_panel_raster` 拿 `min_raster_dpi`（底规范 300）比画布上位图面板的等效分辨率；线条图只有 400 dpi 也算过。
- **导出初值只能取最高档。** `journalExport.ts` 在期刊有 `info.dpi_by_kind` 时取各图类里最大的值当导出分辨率初值（「哪类都满足」），照片也按线条图的 600 / 1200 导，文件白白变大。
- **v2 数据接不上。** ADR 0218 第 2 期盘点（rev27）：带图类条件的 `raster_dpi` 事实里，语气、条件都干净的有 441 刊，只差「这张图是哪类」。

rev27 统计（期刊数据仓库 `tools/check-catalog/` 同口径，按两位盲判复核过的条件值归并）：

- 线条图门槛 810 刊，**全部高于 300**：600 的 799 刊、1000 的 3 刊、1200 的 8 刊。照片 447 刊全是 300；「所有图」（images 之类）804 刊全是 300；组合图只有 6 刊（500 / 600）。
- **「线条图 vs 其它」两类就能表达的占 99%（802 / 812）**，必须三类都分的只有 6 刊。
- 样本几乎全是 Wiley 模板（约 807 刊）；换成别的出版社要重核。只数了数值；`eq`（目标分辨率）仍按现行规则不当下限（golden `dpi-eq-is-not-a-minimum`）。

## 决定

### 一、判的对象

- **画布上的位图面板**（导入的位图素材，`kind == "raster"`）：要知道它是哪类，才能按图类判等效分辨率。这是本 ADR 的主对象。
- **脚本出的图**导出成位图时，软件自己定分辨率；它是哪类可由 manifest 推（有没有 image 类元素），不看像素。只用于导出初值（§六），不进预检。

### 二、图类的取值

取值来自 `profiles/check_catalog.yaml` 的 `ImageKind`（photo / line_art / combination），不另立词表。识别结果另有 `unknown`（判不出）。三个值都保留（组合图有 6 刊要），但**自动识别的目标是先把「是不是线条图」分可靠**：误把照片当线条图会误报「要 600 dpi」，误把线条图当照片会漏报。

### 三、事实只产出一次（同源对的形状）

- **后端产出**：素材扫描时（`app._asset_probe` 一侧）读一次像素，产出 `raster_kind = {status: line_art | photo | combination | unknown, basis: "auto"}`。
  - 读像素有上限：先缩到长边 ≤ 1024 px 再统计，按文件内容哈希缓存，扫描线程里做，不阻塞父进程启动。
  - 判据只用整数统计（颜色数、近黑白像素占比、平滑渐变区占比），阈值留余量；拿不准就是 `unknown`，不硬猜。
  - golden 只存结论，不存统计量。JPEG 解码在不同平台上不逐位一致，新生成器要在 Windows 腿跑一次（错题本 L-179）。
- **用户改判**：面板属性里一行「图的种类：自动 / 照片 / 线条图 / 组合图」，存在面板上（`basis: "user"`），优先于自动结果。
- **两个求值器只读**：`preflight.py` / `preflight.ts` 读面板上的 `raster_kind`，缺席即当 `unknown`；不各算一遍像素。照 `scale_domain` / `bar_baseline` 的先例登记严格同源对与 golden。

### 四、怎样判（维护者 2026-11-30 16:39「当建议」）

- **用户确认了图类**（`basis: user`）：按该类门槛硬判，报警与现在的 `raster-dpi` 同级。
- **只是自动识别**：只按各图类里**最低**的门槛硬判（= 今天的行为，不新增报警）；自动认成线条图且低于线条图门槛时，进「需要你确认」：「这张图看起来是线条图，期刊要求线条图至少 600 dpi；不是线条图可忽略」，一键改成「照片」即消失。
- **`unknown`**：同「只是自动识别」，不提示线条图门槛。
- 理由：ADR 0218 §八「符合只给引擎真判过的、判不了的进需要你确认」；自动猜错了不该让用户看到红字。

### 五、图类门槛怎样到引擎（维护者 2026-11-30 16:39「就按建议」：走 A）

v2 刊包里图类写在 `conditions.artifact_type`，是原文写法（`line art`、`photographs`、`{"relation":"in",...}` …）；归并成 `image_kind` 的规则在期刊数据仓库，已经两位盲判复核（catalog-01 C 类、catalog-03）。

- **A（采用）**：签发工具按已复核的归并表，在事实上**加一个派生条件键** `conditions.image_kind`（原 `artifact_type` 保留）。引文、数值、语气都不变，只是机械推导（ADR 0218 §五「检查项层由证据层加挂靠表机械推导」），推导规则已复核，不逐条重判；新 rev 照常要维护者签发。旧客户端见到有条件的事实一律不折，不受影响。刊包契约允许任意条件键，格式不变。
- B：归并表随客户端分发。与「定义文件不含期刊数据」相抵，且两边会漂移，不推荐。
- C：逐条改事实、按「全部撤回」重判。约 3,900 条，代价最大。

引擎侧（**已被下面「五（修订）」改成三条标量路径，且不再收 `image_origin`**）：v2 折叠把只带 `image_kind`（加可选 `image_origin`）条件、`gte`、语气 required / recommended / preferred 的 dpi 事实折成新规则路径 `min_raster_dpi_by_kind`（`{line_art: 600, photo: 300, …}`）；同一类多个值时不猜、进确认（同现行）。`eq` 照旧不当下限。这一步牵动 `profiles._validate` ↔ `profile.ts`、`journals.py` 的路径白名单 / `QUALIFIER_DIRECTION` / `SEVERITY_BUMP`、`journal_vectors` / `journal_v2_fold_vectors` / `preflight_vectors` 三份 golden。

### 五（修订 2026-12-01，第 5 期落地）：标量路径，不是字典

第 5 期实现时把「折成 `min_raster_dpi_by_kind`（`{line_art: 600, …}`）」改成**三条标量 v1 规则路径**：`min_raster_dpi_line_art`、`min_raster_dpi_photo`、`min_raster_dpi_combination`。理由：v1 规则、来源卡、`QUALIFIER_DIRECTION` / `SEVERITY_BUMP`、严格同源对、`validate_spec` 的形状检查都按「一条路径一个数、一条引文」设计，字典值要给每一层各开一个特例；标量路径每条自带 `src / quote / strength / stage / snapshot`，来源卡与「需要你确认」照旧一条一行。三条路径都在 `journal-base-v1` 里带 `0`（= 没规定，同 `min_line_width_pt` 的先例），其余规范不带；形状上是「数字或缺席」的可选键，不进必填键。

折叠（`engine/journalfacts_fold.py`，常量出自 `check_catalog.yaml` 的 `foldable_by_kind`）：一条 `raster_dpi`（单位 dpi、来源 journal / publisher、语气 required / recommended / preferred）事实，**只在下面全部成立时**折成 `min_raster_dpi_<图类>`：

- `conditions` 里 `image_kind` 是值集内的**单个字符串**，其余条件键只许是原文写法的 `artifact_type` / `figure_type` / `object` / `figure_kind`；没有 `condition_text`；`image_origin` 或任何别的条件键 → 不折（照旧进「需要你确认」）；
- 比较是 `gte`（值是数），**或**是 `interval` 且 `lower` 是数、`lower_inclusive` 为 true——规则值取 `lower`，引文逐字保留。`eq` 不折；不含下界的开区间不折；
- 同一图类出现两个不同的下限时不猜，全部进「需要你确认」（区间的确认行只露下界、比较写成 `gte`）；
- **无条件**的区间（例如 300–600）照旧不折，一个字没变，golden 里有向量钉着。

维护者 2026-12-01「那就加一条窄规矩吧」，逐字：为这几条按图类的路径，**下界是数、含下界（`lower_inclusive` 为 true）的分辨率区间，下界算下限**。这条规矩只在上述三条路径上成立，不扩到别的主语、别的路径，也不扩到无条件的区间。

求值（`preflight.py` ↔ `preflight.ts`，面板输入多一个可选键 `raster_kind = {status, basis}`，用户确认的 `basis: "user"`，自动识别的 `basis: "auto"`，缺席 / `unknown` / 形状不对 = 今天的行为）：

- `basis: "user"`：门槛 = 该图类的下限（`> 0` 才算有）；没有就还是 `min_raster_dpi`。报 `raster-dpi`，等级与今天同一条规则；
- `basis: "auto"`（或没有）：`raster-dpi` 的判据与今天逐字相同；只有自动认成 `line_art`、等效分辨率不低于 `min_raster_dpi`、却低于线条图下限时，多一条**建议级**的新检查项 `raster-dpi-kind-hint`（三套内置规范里都登记成 `suggestion`），不是警告；
- 提示文案不写「期刊要求」：这些门槛里有 `preferred`、`recommended` 的，求值器看不到语气，所以措辞只说「当前检查标准里线条图的 N dpi」，与 `rasterDpi` 的「当前检查阈值」同一口径（§四 的示例句「期刊要求线条图至少 600 dpi」不再照用）。

导出分辨率初值（§六）、投稿核对的路径映射（`submissioncheck.V1_PATHS`，新路径暂按未映射行列出）、RenderCore 的导出检查（只读 `min_raster_dpi`）这一期都不动。

### 六、导出分辨率初值

面板的图类都已确定（用户确认或脚本图由 manifest 推出）时，导出初值按实际包含的图类取最高门槛；有任何一张不确定，照旧取期刊最高档。只是初值，不是判据。

实施（第 6 期，维护者 2026-12-01 对 A / B / C 三点的裁决，`web/src/lib/journalExport.ts` + `exportImageKinds.ts`）：

- **「已定」按保守口径**：位图素材只认用户确认的图类（自动识别的算未定）；脚本图 / PDF / SVG 面板，manifest 精确（`exactPanelRender`）且没有 `image` 元素 → 线条图；有 `image` 元素（imshow 热图不是照片）或 manifest 缺席 / 过期 → 未定。隐藏面板、文字、形状不算；一张面板都没有 → 未定。
- **已定时**：取这些图类各自的门槛（`min_raster_dpi_<图类>`，没有就 `min_raster_dpi`）里最高的；某一类两个都没有就整体回到「期刊最高一档」。仍夹到 `PPI_MAX`、仍是「只升不降」（用户自己的默认值更高就用他的）。
- **未定时的「期刊最高一档」**：除 `info.dpi_by_kind` 与 `min_raster_dpi` 外，现在也含三条按图类路径——只有按图类路径的 v2 期刊（Wiley 式）之前没有任何建议；只对有这些路径的期刊改变结果。
- 投稿保存（`submitExportDefaults`）按要保存的各画布的图类并集取，没有面板的画布不影响别的；没有新的界面文字。


### 七、表达纪律

- 自动识别的结果在界面上写「看起来是线条图」，不写「是线条图」；用户改过才去掉「看起来」。
- 「符合」只给真判过的：没确认图类时，不说「符合线条图要求」。
- ADR 0218 §一 的表里，`raster_dpi_min` 的 `image_kind` 维度从 A 档挪到 B 档（同 `panel_label` 的先例：求值器先要能认出来）。

### 八、分期

1. **ADR**（本文）。
2. **识别事实，不改判据**：后端分类器 + 缓存 + `raster_kind` 进面板事实 + 夹具与 golden（照片、扫描线稿、图表截图、组合图、判不出的各几张）；预检、界面都不读它。先和 #2398（ADR 0219）对好预检文件的先后。
3. **界面**：面板属性「图的种类」一行 + 「需要你确认」的提示文案；先给维护者看真页面、过 agy，再开 PR。
4. **数据侧**：签发工具加派生 `image_kind`（§五 A），新 rev 由维护者签发。
5. **接判据**：`min_raster_dpi_line_art` / `_photo` / `_combination` 折叠（见「五（修订）」）与两侧求值器（判据改动，维护者对该 PR 当面点头）；导出初值（§六）。

### 九、不做

- 不用机器学习模型、不调外部服务：只用 Pillow 的整数统计。
- 不识别矢量面板里的内容类型；不改 v1 目录格式（`info.dpi_by_kind` 仍只作出处与导出初值）。
- 不按图类判色彩模式、文件格式（ADR 0218 B 档，各自另起）。

## 后果

- 线条图分辨率不够时终于能被指出来（Wiley 约 800 刊），照片也不再被按线条图的高分辨率导出。
- 代价：素材扫描多一次像素统计（缩略后、带缓存）；面板属性多一行；一处新同源对；一个新规范字段牵动三份 golden。
- 风险：Wiley 以外的刊样本少；自动识别的误判率要用夹具量过才知道，所以第 4 期之前自动结果只当提示。

## 1.0 收敛纪律

新能力，不在 ADR 0218 的豁免范围内。维护者 2026-11-30 16:39 给豁免（「给」），登记在 `docs/1.0-release-readiness.md` §1.8。接判据那一期（§八 第 5 期）仍须维护者对每个 PR 当面点头。

**修订（2026-12-16，ADR 0155 §14 同日修订）**：上面「语气 required / recommended / preferred」的门槛加上 `unspecified`（没写语气的规定也折，维护者「按你说的办」）；示例 / 允许 / 通常照旧不折。看护向量 `kind-unspecified-strength-folds`、`kind-strength-gates-the-fold`。
