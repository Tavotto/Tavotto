# R 的默认 PDF 设备怎样处理新增中文

在本次 Linux 测试环境中，`Rscript --vanilla` 运行 [figure.R](figure.R) 时使用基础 `pdf()`。脚本用 `pdf.options()` 把画幅设为 5.6 × 3.7 英寸。图中已有中文地名、坐标轴标题与第一行主标题。

1. 用 `chartdoc.open_source` 打开脚本，把 [edits.json](edits.json) 中的两个修改传给 `chartdoc.edit`。柱子变为橙色，主标题新增第二行“新增与迁出户数”。
2. 用 `chartdoc.write_copy` 保存为 `copy.R`。分别在两个空目录中用 `Rscript --vanilla` 独立运行原脚本和副本，不预先打开设备。
3. 对照原脚本的 [Rplots.pdf](before.pdf) 与副本的 [copy_figures/Rplots.pdf](after.pdf)。另见 [svglite 和编辑器的对照图](../r4-axes-faces.png) 第一行。

样例保留了 Linux 上 R 4.6.2 的实际输出。基础 `pdf()` 把汉字画成点。用 `options(warn = 1)` 逐条记录时，原图报告 18 次 `mbcsToSbcs` 转换失败，副本报告 25 次，多出的 7 次对应新标题的 7 个汉字。通过 `svglite` 重画和在编辑器中重开，中文都能显示。

后续核对保存提示时，需区分原件已有的设备限制和编辑中新添的文字。保留脚本的设备选择。
