# 「难看但真实」样例包

维护者反复在**长得像真实论文数据**的输入上撞到 bug，而我们自己的测试图太整齐、一个都复现不了。
这个目录是一套**全部合成**的难看输入：脚本手写、数据由 `generate.py` 确定性生成，**没有任何一份来自用户文件**。
体积远小于 1 MB（只提交 `scripts/` 与生成器；数据 CSV、超长文件名、60+ 文件的文件夹都在用的时候生成）。

- 清单的唯一出处是 `generate.py` 的 `SAMPLES`；下表每个样例一行，id 写在第一列的反引号里，
  `tests/test_ugly_real_samples.py` 核对「清单 = 表」。加样例：先加清单，再加一行。
- 手动看一眼：`python tests/fixtures/ugly_real/generate.py /tmp/ugly`。
- 交付前走查（`scripts/beta_walkthrough.py`，页面 `docs/ci/beta-walkthrough.md`）把这套样例拷进一个一次性项目，对着**打好的包**走一遍。
  下表「用在哪」里的 `W1`–`W7` 是走查的步骤编号：W1 一键排版 · W2 多选数据并合并（`data/merge_series/` 四份连续的文件，Shift 框成一段） · W3 缺包修复入口 · W4 柱状图改配色 · W5 断开订阅 · W6 60 个文件的清单滚到底 · W7 画布上已有的图渲染失败。

## 样例表

| 样例 | 难在哪 | 代表的用户反馈 | 用在哪 |
| --- | --- | --- | --- |
| `bars_stacked_pct.py` | 100% 堆叠柱，柱内有数值标注，图例 4 列放在图内（占满柱顶留白） | 一键排版在柱状图上不收敛；一键排版没有目标期刊 | W1；`test_ugly_real_samples.py` 渲染 |
| `bars_grouped_long_titles.py` | 分组柱，加粗的**很长**的坐标轴标题，两行刻度标签，mathtext（O$_2$ plasma） | 一键排版在柱状图上不收敛；一键排版没有目标期刊 | W1；渲染用例 |
| `bars_value_labels_edge.py` | 柱顶数值标注（加粗 + 单位）、黑色描边、两行刻度含 mathtext | 配色方案没有应用到柱子上（柱子是 patch 不是线） | W1、W4；渲染用例 |
| `bars_rotated_annot_log.py` | 45° 斜放的彩色标注文字压在柱上，对数 y 轴 | 一键排版在柱状图上不收敛 | W1；渲染 |
| `panels_abcd_inside.py` | 四个子图，(a)–(d) 标签**已经由脚本画在图内**（`ax.text`，粗体黑字） | 已画在图里的子图标签（ABCD）被改配色 / 排版时变了颜色 | 渲染；人工看图 |
| `fonts_type3.py` | matplotlib 默认 PDF 字体类型（Type 3）+ mathtext | 导出的 PDF 里是 Type 3 字体，期刊投稿系统不收 | 渲染；导出后人工 `pdffonts` 看 |
| `missing_pkg_invented.py` | import 一个**虚构**的包（`tavotto_ugly_labkit`），哪里都装不上 | 缺包时修复入口藏在检查器里，没打开检查器看不到 | W3；渲染（应以该包名失败） |
| `missing_pkg_repairable.py` | import `humanize`（体积很小的纯 Python 包，PyPI 上有、内置运行时没有）：缺包后能走完整的一键修复（要联网） | 缺包时修复入口藏着 / 装完不重跑 | W3（隔离环境里确定缺；装进隔离的数据目录）；不进渲染用例 |
| `missing_pkg_scipy.py` | import `scipy`（内置运行时带 scipy，所以只在没装 scipy 的用户解释器上才缺） | 同上；用户自己的环境里缺常见包 | 不进渲染用例（结果取决于解释器装没装 scipy：用户终端里的 Python 有 scipy 时，产品会自动改用它，脚本就能跑——走查时撞到过）；人工在没有 scipy 的解释器上看 |
| `fails_halfway.py` | 先画好并保存第一张图，再在第二张图上 `KeyError` | 脚本跑到一半失败，产物与错误卡的关系 | 渲染（应以 `intensity` 失败） |
| `render_then_break.py` | 本来能画出图；`# W7-MARK` 那一行由走查在图上画布之后改写（先换成缺包、再换成一行很长的报错） | 画布上已有的图渲染失败：原因在底部胶囊里被截断、修复入口只在检查器里 | W7（原样渲染）；渲染 |
| `gbk_zh.csv` | GBK 编码，中文表头 `时间(min)` | 多选数据文件时，认不出来的 CSV 被悄悄略过 | 数据扫描用例（`test_ugly_real_samples.py`）；W2 的数据清单里可见（不参与框选，看截图）；W6 的文件夹里有同内容的 `混入_` 副本 |
| `units_second_row.csv` | 表头下面第二行是单位（`s,K,kPa`） | 同上；表头行认错 | 数据扫描用例（`test_ugly_real_samples.py`）；W2 的数据清单里可见（不参与框选，看截图）；W6 的文件夹里有同内容的 `混入_` 副本 |
| `two_tables.csv` | 一个文件里两张表，中间空两行，各带一行标题 | 同上 | 数据扫描用例（`test_ugly_real_samples.py`）；W2 的数据清单里可见（不参与框选，看截图）；W6 的文件夹里有同内容的 `混入_` 副本 |
| `semicolon_decimal_comma.csv` | 分号分隔、小数逗号（`0,75`） | 同上 | 数据扫描用例（`test_ugly_real_samples.py`）；W2 的数据清单里可见（不参与框选，看截图）；W6 的文件夹里有同内容的 `混入_` 副本 |
| `all_text.csv` | 整张表都是文字，没有一列是数 | 同上；全文字表被当成无数据 | 数据扫描用例（`test_ugly_real_samples.py`）；W2 的数据清单里可见（不参与框选，看截图） |
| `empty.csv` | 0 字节的空文件 | 数据清单里出现读不了的行；多选时夹带空文件 | 数据扫描用例（`test_ugly_real_samples.py`）；W2 的数据清单里可见（不参与框选，看截图） |
| `long_column_names.csv` | 三个 120–160 字符的列名 | 长列名撑破数据清单 / 轴标题 | 数据扫描用例（`test_ugly_real_samples.py`）；W2 的数据清单里可见（不参与框选，看截图） |
| `utf16_bom.csv` | UTF-16 带 BOM，中文表头 | 多选数据文件时认不出的 CSV 被略过 | 数据扫描用例（`test_ugly_real_samples.py`）；W2 的数据清单里可见（不参与框选，看截图） |
| `merge_a.csv` | `data/merge_series/` 里四份同一台仪器的数据之一：列名都是 `时间(s)`、`强度(a.u.)`，能合成一张图；这份最好认（UTF-8） | 多选数据文件并合并作图 | W2 |
| `merge_b_units_row.csv` | 同上，但表头下面多一行单位（`s,a.u.`），界面标「没认准」；排在 a 和 c **中间** | Shift 多选一段文件时，当中认不出的 CSV 被悄悄略过 | W2；数据扫描 |
| `merge_c_gbk.csv` | 同上，但文件是 GBK 编码 | Shift 多选时认不出来的 CSV 被略过，合并作图少一份 | W2；数据扫描 |
| `merge_d.csv` | 同上，第四份（UTF-8），Shift 框选的终点 | 同上 | W2 |
| `long-name-zh-script` | 脚本文件名 50+ 个字符：中文 + 空格 + 全角括号，产物也是长名 | 长文件名只显示最后一截 / 尾部被截断（应中间省略、保头保尾） | 渲染用例；素材库卡片与脚本清单（人工看截图是否中间省略）|
| `long-name-zh-data` | 同样长的中文数据文件名（`… 原始数据.csv`） | 同上 | W2 的数据清单（人工看截图是否中间省略）|
| `many-files-folder` | 64 个混杂文件（csv / tsv / dat / txt / 脚本，三个子文件夹，含几份难认的 CSV） | AI 图标压在很长的数据清单上；清单滚不到底 | W6；数据扫描用例 |
