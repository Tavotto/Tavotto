# 科学图表首图复测

从仓库根目录运行。用同一个脚本分别加载改动前、后的 `src`。第一次运行需要联网下载 [Rdatasets](https://github.com/vincentarelbundock/Rdatasets/tree/1dcc2bf5f955cc1224a3e1307256e1fe86b68dae/csv/datasets) 的公开 CSV，之后复用本地缓存。输出目录必须是新目录。

```sh
PYTHONPATH=/path/to/base/src python scripts/eval/scientific_charts/audit.py /tmp/charts-base --cache /tmp/charts-data
PYTHONPATH=src python scripts/eval/scientific_charts/audit.py /tmp/charts-new --cache /tmp/charts-data --baseline /tmp/charts-base/report.json
```

- `cases.txt` 每行指定目标图族、数据集和有序列名。首列为横轴，第二列为纵轴，可选第三列为颜色组。分布图只有一列。只投影指定列，保留原行序和缺失值。时间序列的原列名可能只有 time 和 value，科学单位仍需查阅[来源说明](https://vincentarelbundock.github.io/Rdatasets/articles/data.html)。
- 40 个投影任务覆盖时间序列、组间比较、分布和关系。另 8 个构造表覆盖效应量和区间。其中 3 个反例只检查没有把不匹配或未标明的上下限画成区间，不评价替代图的适用性。
- 走 `propose(understand=False)` 和 `ensure_thumbnail`。逐项查看 `input.csv`、`top.png`、`report.json`。正例核对首图的图族、列角色、完整行数、指纹覆盖，比较与关系图还要求原始点可核。没有备选记失败，渲染异常中止。配对复测要求输入摘要相同；任何由通过变失败的用例使进程非零退出。
- 表里没有提供问题文本。预设问题只代表一种分析目的，例如 cars 关心同一速度下制动距离的离散程度。这里的成功率不能外推为用户满意度或期刊合规率。多任务共用原表，样本也不相互独立。原始点重叠、拟合的科学合理性、图例遮挡仍需看图。
- 另用 `python scripts/dev/data_figure_bench.py --suite public --arm rules` 评测真实论文附件。保留原题答案，分开报告两套结果。

## 数据许可

仓库只放数据集名和列名（`cases.txt`），不含任何第三方数据；CSV 由脚本下载到本地缓存。

- [Rdatasets](https://github.com/vincentarelbundock/Rdatasets/blob/1dcc2bf5f955cc1224a3e1307256e1fe86b68dae/README.md)：该提交的 `DESCRIPTION` 写 GPL-3，README 说明 GPL-3 针对仓库代码，并称无法确定数据本身（行列数字）的许可。
- `cases.txt` 里的数据集按名字来自 R 的 `datasets` 包，其 [DESCRIPTION](https://github.com/wch/r-source/blob/trunk/src/library/datasets/DESCRIPTION.in) 写 `License: Part of R`。
- 各数据集原始出处的使用条款：未核实。

## 方法来源

| GitHub 项目与查阅版本 | 在评测中的用途 |
| --- | --- |
| [editaplot](https://github.com/hang-jin/editaplot/tree/3ecf982/skill/editaplot) | 区分无序关系和有序曲线，保留采集先后与原始配对 |
| [nature-figure](https://github.com/Yuan1z0825/nature-skills/tree/f8896bc/skills/nature-figure) | 输出真实渲染图供复查，避免只看脚本 |
| [academic-figure-skill](https://github.com/TingxiYu/academic-figure-skill/tree/1df9940) | 不删原始观测，对照完整行数 |
| [scipilot-figure-skill](https://github.com/Haojae/scipilot-figure-skill/tree/43098dd) | 区分关系、趋势和分组比较，审查不确定性 |
| [data-visualization](https://github.com/cailmdaley/skills/tree/0d6d068/skills/data-visualization) | 对照变量类型、视觉编码和区间含义 |
| [scientific-paper-figures](https://github.com/wpang4032-oss/scientific-paper-figures/tree/12fdbfd) | 论文原图和说明作为独立参照 |
| [SciVisAgentSkills](https://github.com/KuangshiAi/SciVisAgentSkills/tree/f1a89ca/paraview-viz) | 在输出图上复核变量名、图例与颜色 |
| [figurelabs-edit](https://github.com/figurelabs-ai/figurelabs-plugins/tree/04a6939/plugins/figurelabs/skills/figurelabs-edit) | 对照可编辑图层的工作流，仍走产品已有模板 |

上述项目仅作方法对照，未引入第三方运行时或复制模板。

## 物理测量原表

另有 26 个 CSV 任务，保留原始注释、表头顺序、空值、不同长度的曲线和重复表头。此组考查**整套候选**能否正确表示原表各列。它与上面的首图评测、论文附件评测分别计数。

- XU 的 18 份曲线来自 Zhijie Xu 的 [Scientific Reports 论文](https://doi.org/10.1038/s41598-023-42958-6)和作者发布的[图表数据](https://doi.org/10.5281/zenodo.24095289)，取自[作者仓库](https://github.com/ZhijieXu2022/Dark-matter-halo-mass-functions-and-density-profiles-from-mass-and-energy-cascade/tree/356f28f92ab45cd929677df1aeac331ff0e50582/csv)（CC BY 4.0）。编号对应原图。按图注和列序区分主量、残差等，区分同名参数下的不同序列。
- HEP 的 8 份表来自 [HEPData 62535 v1](https://doi.org/10.17182/hepdata.62535.v1)，使用 [hepdata-converter 的完整 CSV 样例](https://github.com/HEPData/hepdata-converter/tree/dee4664bfda9b014eec57881e83529f79ad250fb/hepdata_converter/testsuite/testdata/csv/full)。表号和 `table_doi` 在各自的文件头。第 1、2 张是给定能量的测量，其余是分箱数据。分别核对统计和各项系统误差，不假定它们独立。
- `physical_tables.tsv` 固定每个文件的 SHA-256、表头行号、记录数及坐标组（按原列顺序）。清单仅供评测，出图引擎不读清单。仓库不收录这组原始文件。下载和结果保存在指定的本地目录。

在装好项目依赖、字体和绘图环境后，从本仓库根目录运行。两个输出目录应为新目录。首次加 `--fetch` 可下载缺少的文件，已有文件会核验摘要。也可以离线提前把文件放进缓存的 `XU/`、`HEP/`。两次加相同的 `--only HEP-01 HEP-05 XU-04` 可只复测三张表。

```sh
PYTHONPATH=/path/to/base/src python scripts/eval/scientific_charts/physical_tables.py /tmp/axes-before --cache /tmp/axes-data --fetch
PYTHONPATH=src python scripts/eval/scientific_charts/physical_tables.py /tmp/axes-after --cache /tmp/axes-data --baseline /tmp/axes-before/report.json
```

逐张调用 `propose(understand=False)` 和 `ensure_thumbnail`，保存 CSV、每张 PNG 和 `report.json`。另用标准库从源文件计数。坐标对必须覆盖完整、不重复、保留非正值、不得附加拟合。不同量可以分格，不能叠在同一坐标轴。分箱须分别保留中心、左右边界、纵轴测量和各来源的正负偏差。固定条件的测量须保留类别轴和同一测量水平。单点待确认、没有候选和字段绑定错误分别列出。只要任一原通过项丢失，比较命令就失败。

这是规则开发用的样例集。单项通过表示列、数量和候选结构符合这些检查。程序不能判定研究目的、复现论文模型、自动识别模拟与拟合的区别，也不保证排版与原图一致。检查误差端点和分格的实际坐标时，另看 `tests/test_ai_data_bin_bounds.py`、`tests/test_ai_data_qualified_measurements.py`、`tests/test_ai_data_indexed_axes.py` 的真实渲染断言。

## 论文工作簿的指定选区

`selected_ranges.tsv` 记录了 6 份现有公开附件、17 个未计分页签中的 237 次选择。文件来自 `tests/fixtures/data_figure_cases/public/`。脚本检查六份来源的 SHA-256，只把文件副本、页签和选区交给产品，期望结果不传给推荐器。它不需要联网。

```sh
# 两次都用此版本的脚本、附件和清单。输出目录必须尚不存在。
PYTHONPATH=/path/to/base/src python scripts/eval/scientific_charts/selected_ranges.py /tmp/ranges-old
PYTHONPATH=src python scripts/eval/scientific_charts/selected_ranges.py /tmp/ranges-new --baseline /tmp/ranges-old/report.json
# 给一组有代表性的选区绘制全部候选
PYTHONPATH=src python scripts/eval/scientific_charts/selected_ranges.py /tmp/range-examples --only R001 R002 R004 R036 R042 R047 R048 R054 R081 R082 R237 --render
```

| 编号 | 复核目标 | 清单中的计数 |
| --- | --- | --- |
| R001–035 | 已有统计量和处理名一一对应，分组字母不作为样本 | 报告行数 |
| R036–043 | 以标题分开的两时间点观测，或自带时钟的三条轨迹 | 各列观测数 |
| R044–047 | 处理条件、剂量、表面张力，区分原始观测和汇总值 | 各组样本量 |
| R048–053 | 同一横坐标上各有缺项的两个系列 | 各系列观测数 |
| R054–080 | 深度剖面，水样参照和未定量位置单独核对 | 有效坐标数、未绘行数 |
| R081 | 取样深度和水深分工，第三个量只用作着色 | 有效坐标数、未绘行数 |
| R082–213 | 按量分图，单个读数不丢、缺测不补零 | 按个体排列，每个个体依次列出两个量的读数个数 |
| R214–237 | 各组时间、均值、原表标准误一一对应 | 每组时间点个数 |

`report.json` 保存每次推荐的列、图层、有效数及误差信息。比较时只接受同一份清单和同一组编号，逐一列出新增通过和丢失项。丢失原有通过项时退出码为 1。普通检查对照首选，涉及多个量、独立时钟或颜色图时同时对照相应候选。两列原始点按分组作图时，接口不返回各组计数，R036–041 只对照列、层叠顺序和漏画行。加 `--render` 还会通过工作进程保存每张 PNG。支持从输出核对图形，脚本本身不评价可读性和论文结论。

这是开发中的复测清单。R047 与前三个分段重叠，R048–053 有跨页重复。132 个个体选区去重后是 83 组数据，24 个标准误选区有 15 组不同数据。所有计数按选区报告，不能和 114 个整表任务相加，也不衡量从整页自动找到目标区域的成功率。
