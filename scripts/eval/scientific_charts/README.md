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
