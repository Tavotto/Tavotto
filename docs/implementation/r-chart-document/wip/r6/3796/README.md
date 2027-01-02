# C · #3796 分组、分位线、箭头与文字

暂停时的正式头为 `75956c5ab`，接续 `745f83f83` 补箭头模块的打包清单。`examples` 来自第三批独立手写脚本，`run_examples.py` 取自 `manual3.py`。这一批手测在已有 A、B、图例和坐标文字改动的隔离组合完成，单独取正式头没有这些组合能力。后续图例、裁切和文字度量的隔离修正由产品存档另行记录。

## 当轮结果

27 份中，22 份通过打开、修改、存副本、独立 R 重画和重开。`q-1`、`ink-1`、`dodge-1`、`dart-2`、`word-2` 另核撤销，恢复后 SVG 与初开逐字节相同。`arrow-broken`、`arrow-path`、`arrow-relative` 按 `r_line_style` 拒绝。

|原样本|当时的结果|另存对照|
|---|---|---|
|`edge-2`|色带、矩形、折线与反向翻转坐标合用，打开报 `r_coordinates`|`edge-4` 改用点层后通过|
|`edge-3`|对数轴上的矩形以 `-Inf` 起始，打开报 `r_missing_values`|`edge-5` 从 0 起始后通过|

22 份预览与重开中，17 份 SVG 字节相等。`dodge-1`、`dodge-3` 的点径路径差 0.000001 pt，栅格一致。`q-1`、`q-2` 的标题位置最大差为 0.009424、0.002 pt。`edge-1` 的透明度从 0.61 变为 156/255，单通道差一个色阶，A 后续另做透明度修正。旧结果仍列原差异，不以此后的修正改写。

三张 `r6-groups` 并排图按下列顺序取样，另有 `word-4` 纯文字旋转图。

|图|从上到下|
|---|---|
|1|`q-1 ink-1 dodge-1 guide-1 edge-1 dart-1 word-1`|
|2|`q-2 ink-2 dodge-2 guide-2 edge-4 dart-2 word-2`|
|3|`q-3 ink-3 dodge-3 guide-3 edge-5 dart-3 word-3`|

## 补充输入和独立探针

- `heads` 来自第五轮箭头探索。实际尺寸、双端、零长、极短、空心、开放虚线、翻转和多段等都保留原始输入。早期 `a-tiny` 的相对单位与 `a-bad` 的闭合虚线均报 `r_line_style`。不能从本组推断越过纸面的箭翼也已经通过。
- `quantiles` 来自第五轮分位线探索。包括同高分位点、反向数值轴、横向、翻转、分组及叠层。早期 `q-high` 报 `r_violin_quantiles`，`q-reverse` 在补反向数值轴后通过原图核对。
- `annotation` 来自第十三轮文字字形和图层归属探索。`annot-bar` 当时报 `r_styled_text`，`annot-false` 报 `r_geometry_unrecognised`，其余 5 份完成原图对照。它们用来区分真实的注释、同名文字、空串及缺行。
- `probes/inspect.R` 为独立的图层和图例读数，`probes/arrows.R` 记录不同箭头的物理参数和 SVG，`probes/article.R` 记录文字行和字形。用 `Rscript --vanilla 脚本路径` 在空目录执行。`arrows.R` 还需传一个新的输出目录。若脚本逐项捕获 R 错误，请看实际输出，不能只看进程状态。

用 `python -X utf8 run_examples.py 新输出目录 q-1 dart-2 word-2` 可复用原批次的核对步骤。脚本测量实际输出设备尺寸和面板文字升降部，再按原步骤比较图元。这份旧脚本早于后续文字分界联调。输出目录应在样本目录外，逐份检查结果 JSON。所有 R 输入和步骤数据保留原字节，Python 脚本仅更改寻找样本的路径，调整后没有重跑。
