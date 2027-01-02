# B · #3790 箱线图、小提琴图、抖动与共享键

正式头 `9fe2720c3`。`examples` 来自第二批手写脚本，`run_examples.py` 取自 `second/manual.py`。用 `python -X utf8 run_examples.py 新输出目录 box-1 arch-2-svg` 可选取个例。结果见各自 JSON 的 `ok` 字段。新输出目录须在样本目录外。

## 实测和失败

在 `30f42aa8d`，`box`、`arch`、`wind`、`rain` 依次覆盖箱、小提琴、抖动、箱上叠点。16 份中 13 份通过往返。带缺口的箱体和带分位线的琴体分别按 `r_box_notch` 和 `r_violin_quantiles` 拒绝。C 后续已有分位线支持，早期拒绝只适用于这轮基点。

`arch-2` 已打开、编辑并写出副本，另起 R 执行时退出码为 1。当时默认 PDF 设备没有注册 Noto Sans CJK SC，独立核对也在原件上见到字形警告或 `invalid font type`。同数据的 `arch-2-svg` 用 ggsave 输出 SVG，`arch-2-direct` 直接开 svglite 设备，两者通过。保留原失败与两种变体，不能把显式设备成功算作默认设备通过。三幅并排图按 `box、arch、wind、rain` 排行，第二组使用 `arch-2-svg`。

连续两次编辑并列抖动时原来会丢失槽位边界，并在 `seed=NULL` 时影响下一次抽样。该修正已在 `d9af4eb6d` 进入正式头，随后 `9fe2720c3` 仅明确了测试读取 SVG 的编码。下列原探针不能替代连续编辑的正式回归。

## 隔离样本

- `keys` 取自第九轮共享图例实验。逐格核对成员，包括反序、空白文字、底部图例、横向箱、组内缺项、箱与抖动点共键等。共享键按原顺序登记成员，只有一项样式在成员间一致才让该项随动。`box-group` 同一原件曾分别用于整组、一只以及改后再撤销，不重复存相同文件。`slot-even` 为同次协作的自造同色反序图，用于确认能否在色标映射前区分离散值。
- `brackets` 是第十一轮用箱体、独立线段、注释文字组成的显著性标记。原始预览核对中 `s-basic`、`s-key`、`s-names` 通过。`s-turned` 在翻转后有文字和笔画的 `paint_order` 差异，保留旧例供定位，不能据其余三例推断它也已通过。
- 共享键和独立图例都需相应的图例实现。旧组合里，同一箱或琴层把填色与描边分成两套图例仍可能得到 `r_legend_unrecognised`。早期同色映射实验只证明值及顺序可测，不代表产品已经支持全部同色组合。

## 独立探针

用 `Rscript --vanilla 脚本路径`，额外输入用绝对路径。除说明外，请从空目录启动。

|脚本|参数和用途|
|---|---|
|`probes/inspect.R`|传一个已经创建的输出目录。第二轮脚本记录各包版本、几何和位置参数，写出真实 SVG。|
|`probes/mix.R`|从产品源码根目录运行。读取 `r_layer_offsets.R`，对照三类种子、横纵各三种宽高。原来 27 组的坐标和后续抽样状态相同。|
|`probes/dodge-rng.R`|第三轮的位置算法对照，归本批并列抖动。原来 48 组的中心、槽位边界、随机状态均相符。|
|`probes/seed-state.R`|第八轮独立抽样核对，参数为一个或多个包含 `figure.R` 和 `copy.R` 的目录。需用含确定种子的原件。|
|`probes/paired.R`|传 `keys/slot-even.R`。第九轮探针对照未映射组别、反序后的键号、坐标翻转、小提琴和抖动。5 份对照的构图数据、分组及随机状态一致。|
|`probes/font-check.R`|原名 `second/font-check2.R`。依次传 `examples/arch-2/figure.R`、当次写出的 `copy.R` 和新的外部目录。分别用 PDF、svglite 和默认设备核对原件与副本。|

`paired.R` 和 `font-check.R` 改用参数取得路径，Python 脚本改为从自身目录取样本。原始图和编辑步骤保持原字节，路径调整后未重跑。
