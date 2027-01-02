# R4 坐标轴、主题和公式 · #3792 暂停交接

[暂停通知](https://github.com/Tavotto/Tavotto/pull/3796#issuecomment-8297844660)已取消同步。这里的 R 脚本、编辑参数与手测程序均为 R4 自造样本，按原字节保留。以下实测均在暂停前完成，整理时没有重跑。尚未合入的公式读取增量单独放在 [formula](formula/README.md)，它的依赖和验证版本早于正式头。

## 版本与状态

[坐标轴 PR](https://github.com/Tavotto/Tavotto/pull/3792) 以 `feat/r-chart-next` 为目标，冻结头为 `c760e94ab377bb84f4b2817bae76e141055a7fa7`。`d75728799` 已同步图例。`f4d564ef4` 已把 `chartlegend.py` 列入 `packaging/tavotto.spec`，并为 `test_chartdoc_r_legend_edits.py` 的一处和 `test_chartdoc_r_legend_swatches.py` 的两处文本读取写明 UTF-8。三处均在该正式头内，不需要再次套用图例分支的修正。

`1e1bbc3e1` 已恢复优先报告重复柱等图层错误的次序。`b08fde622` 已按 SVG 的初始值与继承关系处理零长平头线，保留半透明端帽叠画。`c760e94ab` 按实际中文粗体字形检查往返或精确拒绝。最后的[维护者复核](https://github.com/Tavotto/Tavotto/pull/3792#issuecomment-8286323400)覆盖 Matplotlib 3.11.2 和 3.10.9，剩余两项公共护栏属于 #3807。本目录不带公共改动。

## 16 组独立往返输入

每个 `manual/` 子目录只留 `figure.R` 与 `edits.json`。后者依次是编辑动作、宽和高（英寸）、重画断言。`hand.py` 调用实际文档与保存接口，检查源脚本不变、编辑、按对象撤销、保存预判、写副本、独立 R 重画、重开与预览。

| 关注点 | 样本 |
| --- | --- |
| 标题和字形 | `households` 中文粗体与两行图题，`cycles` 四边独立字形，`stages` 粗斜体与标题字号翻倍 |
| 锚点与符号 | `channels` 负角度与 12% 对齐，`hanging` 中文多行，`rings` 长短行交错，`rates` 特殊字符与空标签 |
| 主副轴 | `water` 顶部与右侧主轴，`daylight` 日期转周数，`drift` 反向轴与单位换算，`hydrogen` 对数轴与旋转副轴 |
| 主题与显隐 | `quiet` 深色主题，`deep` 空白主题，`tab` 只隐藏刻度字，`inward` 顶边朝内刻度 |
| 应拒绝 | `thinner` 零长圆头线仍有 8 个墨点 |

`040211571` 的前 15 组通过，逐对象撤销后 SVG 恢复原字节。`thinner` 在打开时以 `r_picture_mismatch` 拒绝，未产生文档或副本。另一次独立对照在副本自身开启的设备上读实际尺寸，15 组尺寸都正确，与按已知尺寸重画的结果做 288 dpi 比较也全部相同。历史 `hand.py` 先收集图再指定画幅重画，仅能复现第一组检查。字体替换可能影响中文粗体，需结合冻结头的字形判据判读。

## 逐边画序

`sides/` 的 15 个三点图来自 `f1d9dbdeb` 到 `7e771ae9f` 的独立诊断。原问题在 `theme_bw()` 配右侧副轴和 −2 pt 刻度时就能出现。网格盖住朝内短线，R 中的灰色笔画被预览中的浅色网格取代。不能通过放宽颜色或位置判定消除差异。

- `main`、`simple`、`sec` 分别只用主轴、复制副轴和换算副轴。`dual`、`greenframe`、`cross`、`crossflip` 区分边框、不同颜色的四边及主副轴换侧。`letterT`、`letterB`、`letterL`、`letterR` 将旋转文字移向面板。`plain-except-word` 与 `plain-except-tick` 单独隐藏文字或笔画。这 13 张在当时的隔离候选上均通过原图核对，不能据此推断做过编辑往返。
- `cross-off` 与 `cross-off-line` 关闭面板裁剪，第二张另加边线。在旧版与候选上均有缺笔或叠放差异，保留 `r_picture_mismatch`。没有为这两张引入额外样式字段。

## 恢复后如何复用

仅在明确恢复后，在新建的可写副本里运行。把环境变量 `E` 设为本目录副本的绝对路径，从该副本调用预先配置好对应 Tavotto 源码、工作进程、字体、ggplot2 和 svglite 的 Python。使用 UTF-8 环境，R 代码和编辑断言只取这里的自造输入。

- `python hand.py drift daylight cycles thinner` 可以先比较正常与拒绝路径。省略名称可遍历全部。逐项检查生成的 `result.json`，脚本会捕获错误，`thinner` 预期记录为打开失败。
- 对 `sides/*.R` 先用真实 R 打印，随后经 `chartdoc.open_source` 和 `chartdoc.render` 比较逐笔结果。优先查边框与角点、交叉的主副轴、旋转文字和短线。归属与遮挡的正式回归随 `7e771ae9f` 保留。
- 公式材料需独立前置版本。请先看 [增量说明和六个间距反例](formula/README.md)，不要用正式轴头冒充已含公式读取。
