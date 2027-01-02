# A · #3788 参考线、线段、色带、面积、拟合与密度

正式头 `0a68864b7`。`examples` 是第一批手写脚本，原验证脚本为 `manual2.py`，现为 `run_examples.py`。在 `e2b4c2714` 的结果中，`cycle-1…4`、`bounds-1…3`、`mass-1…3`、`fit-1…3`、`density-1…3` 均完成往返。`refused-arrow`、`refused-axis`、`refused-order` 分别得到 `r_line_style`、`r_coordinates`、`r_layer_count`。后来的 C 批增添了箭头能力。早期重画遇到空 SVG，修正了独立重画脚本对已保存副本的取图方式，再用已保存副本或从头复查。

## 审阅后的实测材料

第 1–7 项、透明度及合键修正在隔离组合中核对，含图例依赖。它们没有写入上述正式头。

|目录|来源及原实测|
|---|---|
|`grouped`|第四轮自造图。`ra` 面积、`rd` 和 `rc` 密度、`rr` 色带叠线、`rh` 直方图与密度、`rs` 散点与拟合、`ru` 贴边矩形。保留有无图例、不同方向和叠放顺序。这里记录原图核对，未给每份补写回结论。|
|`panel`|第十四轮同一批 15 份输入，在两套组合做前后对照。`left/right/top/bottom` 的同侧无穷边由 `r_layout_unrecognised` 改为 `r_unbounded_rect`。`touch` 与 `two` 仍拒绝为 `r_unbounded_rect`，`missing` 为 `r_missing_values`。其余 8 份原 R 读取均成功且画面不变，包括有限等值端与反向端。该判据仅针对 R 读取。|
|`mixed`|第十五轮直方图和密度合键。11 份真 R 原图中 9 份通过。`mix-only-fill` 与 `mix-distinct` 分别隐藏描边图例和拆分标题，改动前后均有 `legend_paint`。`top` 和 `bottom` 涵盖反序的独立色标。`mix-base` 来自同次协作的三组自造数据。|

`sample_style.facecolor` 用于面板无填色而图例样本有色的合键。拿掉密度笔宽写回修正时，打开仍可成功，预检会拒绝。透明度修正单独检查过 3 个往返和 1 个 26 层对照。只还原透明度处理，3 份往返均能复现 `82/255` 或 `156/255` 的偏差。旧档和兼容范围应以实现所在的隔离分支为准。改变面板范围的预览和存回是不同能力。

## 独立复查

从空的外部目录执行 `Rscript --vanilla 脚本路径`。附加参数应为绝对路径。

- `probes/specimen.R` 来自早期几何探针，输出 ggplot_build 结果与若干 SVG。`probes/styles.R` 对照标量与向量的透明度。
- `probes/opacity.R` 原名 `alpha/probe3.R`。第一个参数传待查版本中的 `src/tavotto/resources/chart_r` 目录。脚本从 `r_lines.R` 提取 `trace_ink`，另以 svglite 量取 2,144 项。旧算法下有 3 项画出透明度与向量结果存在差异，标量与向量有 4 项不同。标量与画出值相符，尤其注意 `1/255`。输出 `alpha3.csv` 和 `source3.svg`。
- `probes/mixed-key.R` 原名 `fifteenth/probe.R`。从产品源码根目录运行，唯一参数传 `mixed/mix-base.R` 的绝对路径。它读取项目的 R 图层脚本，打印原始和修改后各层颜色、样本与笔宽。
- `probes/gallery.py` 取三列原图、打开画面、独立 R 重画。设置 `R6_BOLD_FONT` 指向 Noto Sans SC 粗体文件，准备 Pillow 与 `rsvg-convert`。从空目录调用 `python gallery.py 结果目录 图名 样本名…`，输出写到当前目录的 `proofs`。可复用其他两批结果。并排图 `r6-statistics-2` 行序为 `cycle-2 bounds-3 mass-2 fit-2 density-2`，第三张为 `cycle-3 bounds-1 mass-3 fit-3 density-3`。

上述两个 R 探针和画廊脚本将本机路径换成参数或工作目录。`run_examples.py` 从自身目录读取 `examples`，例如 `python -X utf8 run_examples.py 新输出目录 cycle-2 fit-2`。原始图脚本和编辑步骤保持原字节，路径调整后未重跑。
