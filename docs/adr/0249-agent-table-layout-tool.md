# ADR 0249：Agent 读表格工具——看结构（`look_table` / `tavotto_data_layout`）+ 照结构读

日期：2026-12-21 · 状态：**Accepted**（维护者 2026-12-21 Desk c-048ec56e03 定范围「三步都做」，c-67018f696d 定下文两处取舍）
编号：0249，已在 `refs/adr-reservations/0249` 预留。
相关：[0215](0215-data-figure-model-written-scripts.md)（让 AI 整理数据）、[0246](0246-data-figure-real-headers.md) / [0247](0247-data-figure-table-layout.md)（规则读表：多层表头、几块数据、每行一组）、
[0248](0248-agent-tool-parity.md)（工具目录与两条路线对齐）、[0236](0236-data-figure-agent-tools.md)（数据出图的宿主工具）。

## 问题

1. **规则读表到头了。** 公开考卷 60 张里还有 14 张规则读不成（2026-12-21），其中 10 张是同一种情况：一张工作表里并排 / 上下放着几块表（主表 + 统计结论、几个小图各自的数据）。
   ADR 0247 定的是「几块都是数据就该问用户读哪块」，但维护者 2026-12-21（Desk c-94794d13a7）没有选做选块界面，而是要「一个读取表格的工具，让 agent 也能把各类复杂的表格提取结构，然后来进行读取和分析」。
2. **agent 读 xlsx 很吃力。** 「让 AI 整理数据」的 agent（ADR 0215，`prepare_tools`）读原始文件只有 `read_file` / `sample_file` 两种字节窗口。xlsx 是压缩包，窗口里是乱码，agent 只能先写一段脚本去摸结构、试跑、再改——
   一张表要花掉好几次试跑，合并单元格、空行分开的块、表头几层这些它看不到，常常读错或去问用户。
3. **外部 agent 也一样。** Codex / Claude Code 经插件只拿得到 `tavotto_data_inspect`（文件夹摘要）和 `tavotto_data_propose`（规则出备选），规则读不成的表它们也无从下手。

## 决定

一个引擎函数、两个工具名（ADR 0248：一份能力、两条路线 `pair` 互指），加上「照结构读」的读表函数。

### 一、看结构：`adf.table_layout(path, sheet=None, window=None)`

只读，返回一张工作表的**结构**与**有界的格子窗口**：

* `sheets`：工作簿里每张工作表的名字与已用范围（`A1:AE24`）；
* `window`：所选范围内的格子，按 A1 坐标给（`{"B7": "Class B", …}`，空格不列）；一次最多 `LAYOUT_ROWS = 40` 行 × `LAYOUT_COLS = 26` 列、每格最多 `LAYOUT_CELL_CHARS = 40` 个字符（截断处标 `…`）。
  不给 `window` = 从已用范围的左上角起；给了就是翻页（agent 照 `next` 字段往下 / 往右翻）；
* `merges`：窗口内的合并单元格（`B7:F7`）；
* `blocks`：Tavotto 认出的几块（`xlsx_blocks`，每块范围 + 是不是数据 + 第一行的几个名字）；
* `reading`：规则读法——读得成时给表头在第几行、表头几层、列名、行数、`layout`、`region`；读不成时给稳定码（`data_header_invalid` …）和一句原因（「这张表有 3 块数据」）。

CSV / TSV / 文本表同一个函数：`sheets` 为空，`window` 是解析后的行列（按嗅探出的分隔符），`blocks` 只有一块。

### 二、照结构读：读表函数对 agent 公开

规则读表与生成脚本用的是同一个 `read_xlsx(path, sheet, header_row=None, units_row=False, layers=None, region=None)`（公共运行时模块 `tavotto_plot_<hash>.py`，ADR 0178 / 0247）。
agent 看完结构后，**整理脚本 `prepare.py` 直接 import 它**按范围、表头行、层数读，不用自己从压缩包解析：

* 试跑时 Tavotto 把当前版本的运行时模块放进候选目录（与 `prepare.py` 同级、只读）；采用时 `prepare.py` 落进 `<数据文件夹>/tavotto_figures/`，
  那里本来就放着同一个运行时模块（「只新建、不覆盖」，文件名带内容哈希，旧脚本仍 import 它当时那一份）。ADR 0215「采用只带一个脚本」的契约不变：运行时模块是 Tavotto 生成的公共文件，不是 agent 写的第二个脚本。
* 系统提示加一段：表格类文件先 `look_table`，再用 `read_xlsx` / `read_delimited` 按看到的结构读，读出来再整理（转长表、配误差列、选块）。
* 读表函数的错误照原样返回给 agent（稳定码），agent 可以换范围再读。

### 三、外部 agent：`tavotto_data_layout`

插件加同名能力（宿主名 `tavotto_data_layout`，目录 `pair` 指向内置的 `look_table`）。参数：`folder`、`table`、`sheet`、`window`；返回与第一节相同。
`tavotto_data_propose` 加一个可选参数 `reading`（`{sheet, region, header_row, layers}`），让外部 agent 看完结构后指定读哪一块；Tavotto 照规则核（范围在表内、表头行在范围内），核不过当没给。
这一条也让内置的「从数据到图」能用上 agent 选好的块：整理 agent 的 `finish` 可以只交 `reading` 而不写脚本（表本身已经整齐、只是不知道读哪块时）。

### 四、发给模型什么（隐私）

* **内置**（整理数据）：`look_table` 返回的格子窗口与 `read_file` 的原文窗口同一类，**算进同一个累计上限 `SOURCE_TOTAL_MAX`**（按返回的字符数计），同样过 `readscope.scrub_secret_shapes`。
  维护者 2026-11-27 批准的隐私说明「AI 会读到这份文件的内容（开头、抽样的行，需要时是更多内容）和它写的脚本的运行结果」已经覆盖，**文字不改**；`prepare_tools` 模块说明里的外发清单加一条。
* **外部 agent**：发给用户自己连接的 AI（Codex / Claude Code），与现在 `tavotto_data_inspect` 的列名 / 样本同一类；单次窗口有界，不整份给。
* 不发：绝对路径、主目录名、别的文件。

### 五、分期

1. **第 1 期**：`adf.table_layout` + 内置 `look_table`（`prepare_tools`）+ 系统提示一段；工具目录登记。
2. **第 2 期**：`prepare.py` 可 import 运行时模块（候选目录放模块、采用时核对它在）；系统提示补「照结构读」。
3. **第 3 期**：宿主 `tavotto_data_layout` + `tavotto_data_propose` 的 `reading` 参数 + 整理 agent `finish` 交 `reading`。

每期单独 PR；第 1、2 期不改界面。第 3 期的 `reading` 若在界面上显示（「读的是 D2:H80」），那一句文案另发卡。

### 六、怎么算做成

* **离线**：考卷里规则读不成的 14 张，`table_layout` 都给得出结构（不抛异常、块与合并单元格与人工标注一致）；有单测。
* **真模型**（只在本机用 `sub:codex` 跑，跑之前先问维护者）：同一批表交给整理 agent，比较有工具前后「整理出的表结构对」的张数与平均试跑次数。留出集照旧只量不调：
  工具与提示按开发集与合成夹具写，留出集的结果单列。

## 不做

* 不做选块界面（维护者 2026-12-21 选「先不做」）；规则读不成时界面照旧提示，用户可以点「让 AI 整理数据」。
* 不让模型写的代码在本进程里跑（ADR 0215 的边界不变）；`look_table` 是 Tavotto 自己的只读函数。
* 不放宽 64 列上限（另议）。

## 维护者的裁决（2026-12-21，Desk c-67018f696d）

1. 单次窗口：**40 行 × 26 列、每格 40 字符**（推荐项）。
2. 外部 agent 经 `reading` 指定的块：**Tavotto 核过范围就照读，不再问用户**（推荐项）。

## 实施记录（2026-12-22）：第 3 期的 `finish` 交 `reading`

整理 agent 的 `finish(reading={sheet, region, header_row})` 由 Tavotto 按固定模板写出 `prepare.py`，再走原来的检查与采用；采用契约与界面不变（ADR 0215 同日修订）。没有 `layers` 参数：表头几层由规则读表自己定。
