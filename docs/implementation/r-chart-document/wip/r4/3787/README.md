# R4 图例 · #3787 暂停交接

[暂停通知](https://github.com/Tavotto/Tavotto/pull/3796#issuecomment-8297844660)已取消原定同步。这里保存 R4 自造的独立输入与复现程序。下列结果来自暂停前的记录，存档时只核对文件字节，未重新跑图。未附原始运行日志、预览、应用生成的副本或用户文档。

[图例 PR](https://github.com/Tavotto/Tavotto/pull/3787) 从 `feat/r-chart-next` 的 `69f16ac26` 开始，在 `62ed1d9e0` 同步到 `331d4d919`。冻结头为 `423135469285a2f0b471f5e888aa091ea14146e9`，其中 `36a945126` 处理同一图例各格样本的 SVG 归属，末次提交只改行序测试取字。冻结头的 `tests/test_chartdoc_r_row_order.py` 复核 11 项通过。这里没有要叠上去的产品补丁。

## 画面、系列和编辑

- `manual/` 每例保留原 `figure.R` 和 `edits.json`。后者按顺序给出编辑动作、宽和高（英寸）、独立 R 断言。`manual-check.py` 从原始脚本打开，核对原图，编辑、等待保存预判、按对象撤销、比较恢复后的 SVG，再写副本、用 R 重画、重开并检查源脚本和系列身份。
- `73906b58a` 起的首轮有 11 例通过。`hidden-sites`、`partial-bars` 核对隐藏或删减条目后的系列，`inside-prepost`、`left-rows`、`lower-evening`、`upper-harvest`、`tall-gaps` 覆盖位置、行列和间距，`intervals`、`strokes` 覆盖复合层，`white-dots` 和 `multilingual` 覆盖白底、点和中英文。`missing-category`、`separate-symbols` 早期曾在图面核对处失败，原输入与编辑在 `f0fc30b02` 复测均通过。本目录选入 13 例，计数少于 PR 全部手测。
- `legacy/` 是柱、隐藏图例和反序的旧图对照。`guide/` 另留横排、键宽、分居两侧、筛选和三类误差图元。`grid/keys.R` 直接查看构建后的键、图层和槽位。`guide-profiles.R` 独立生成 11 个案例，对比点线顺序、逐键大小、线宽、透明度和同时映射颜色与尺寸。仅有设备输出或构建信息的案例不能算作可编辑往返通过。

## 保存预判的遗留

[当时的分项记录](https://github.com/Tavotto/Tavotto/pull/3787#issuecomment-8274061457)对应 `partial-pre/`。12 组原始 R 图已由 `partial-raw.R` 按每例画幅独立重画。包含只改数据、只改不可写项、同一对象混合修改、很小的数据变化等。`allowed` 和 `blocked` 是原实验拟检查的分类，仅以下两组有完整的分开保存对照。

| 输入 | 冻结头的实际行为 |
| --- | --- |
| `seasonal` | 图例标题、次序与显隐混入柱色和两行图题后，预判返回 `r_label_write_unsupported`，不产生副本。只提交柱色与图题则能写入。 |
| `narrow-window` | 轴范围、刻度长度和点色一起提交时收到 `r_write_only_bar_colours`，提示与点图不符。只提交点色就能写入。 |

两例均验证独立 R 重画与只含可写项的预览相符，和包含所有修改的预览不同。`partial-probe.py` 故意断言旧的整体拒绝，`partial-verify.py` 核对独立重画和设备实际尺寸。脚本没有实现新的保存策略。`partial-title-back.py` 另查 `upper-harvest` 中 `Site` 改为 `Village` 再还原，用图例父对象或标题文字两条路径均恢复原 SVG，但仍返回 `r_label_write_unsupported`。别名路径还保留两条记录。上述行为与提示均未定案。

## 恢复后如何复用

只在明确恢复后使用。取本目录的独立可写副本，以该副本的绝对路径设置 `E`，当前目录设为该副本。使用已配置相应 Tavotto 源码、工作进程、字体与 R 包的 UTF-8 环境。仅运行这些自造输入，R 脚本和编辑断言会执行代码。每轮使用新的目录，避免原脚本拒绝覆盖已有输出。

1. `python manual-check.py upper-harvest white-dots missing-category`。省略名称会遍历 `manual`。逐个查生成的 `result.json`，脚本会捕获单例错误，不能只看进程退出码。该历史驱动先收集图，再按指定画幅重画，无法单独证明副本自己选择的设备尺寸。
2. 完成 `upper-harvest` 后可用 `python partial-title-back.py` 检查标题别名。`Rscript --vanilla guide-profiles.R profiles` 和 `Rscript --vanilla grid/keys.R` 可分别在真实设备复核键。
3. `Rscript --vanilla partial-raw.R partial-pre` 需要恰好 12 个原目录。随后运行 `python partial-probe.py "$E/partial-pre" seasonal narrow-window`。把冻结头的 `tests/test_chartdoc_r_multilayer.py` 只读提供在 `$E/review/tests/`，再运行 `python partial-verify.py seasonal narrow-window`。校验程序从当时的 `_run_copy` 提取设备观察代码，函数结构改变时应先逐行复核。
