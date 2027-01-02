# R1 折线与散点的独立复现材料

来源为 [#3771](https://github.com/Tavotto/Tavotto/pull/3771)，归档参照头 `58d60509c0d3463477f1f74d96dc3e434df3832b`，合入点 `1a1395da1`。这里保存开发时另写的 54 份单图输入与配套脚本。图中数据均为自造。此前的实现、正式测试和并排图留在原提交。这里的裁切用例检查面板边沿与散点叠放，早于 #3794 的纸外路径改动。

## 优先看的反例

| 入口 | 已知实测与限制 |
| --- | --- |
| `outline-manual.py`、`outline-inspect.R`、`outline-finish.py` | **额外的精度断言未过**。在 `cc882b3c3` 给透明正负柱的中柱改描边。R 将 1.05438 mm 换算为 2.250001257874 pt，和 2.25 的差超过脚本的 0.000001。两次都失败。继续核对得到预览、独立 R 重画和重开都为 8 条原色边与 4 条新色边，后者均显示 2.25 pt，撤销还原。原断言保留，见[实测](https://github.com/Tavotto/Tavotto/pull/3771#issuecomment-8197030646)。 |
| `order-probe/clip-off/chart.R` | **早期候选仍有差异**。保留默认网格与刻度，点心在面板角上，关闭裁切。开发记录 `after-2` 的 18 份输入中，17 份画面核对无差异，唯独这份仍报白色笔画、图元和 `paint_order` 差异。可与 `clip-on`、去网格和刻度的 `clip-safe-off`、`clip-safe-on` 交叉看。此处没有正式头复测结论。 |
| `ink-empty.py` | 在 `f7f4d98ba` 将无描边、缺失填充的 21 号点改色，预判和保存均报 `r_copy_differs`，原始脚本未变。[后续修正](https://github.com/Tavotto/Tavotto/pull/3771#issuecomment-8194376023)在 `14525019b` 通过正式往返用例。 |
| `order-probe/direct-use.py` | 曾把散点片段的裁框直接移到 SVG 的 `use` 上。4 份试验的渲染均有像素差，最大单通道差 185。保留这个被否定的简化作法供对照。 |

## 复用方法

以下都是旧实测，归档时未运行产品、R、浏览器或 pytest。除 `opaque-marker.py` 改为从 PATH 找 `rsvg-convert` 外，脚本内容照存。样本保留 R 文件原始字节，去掉重复的同一份零值对数轴样本。旧脚本会写出或重写图、模型和自造输入，**在临时副本中使用**。设 `E` 指向本目录的临时副本，使用相应版本源码、项目测试环境与独立的 HOME、缓存和数据目录。Python 需能导入该检出的 `src`、测试模块和 `tests/support`。R 需 ggplot2 4.x、svglite、jsonlite，取像素另需 Pillow 与 rsvg-convert。

1. `probe-data` 下有 33 份单图脚本，含缺失标签、日期、反向和对数轴、图例、点形与透明笔。可把任一 `plot.R`、`figure.R` 或 `estimate.R` 单独交给 `chartdoc.open_source`。在空目录独立运行 `probes/probe.R` 或 `probes/structures.R` 可查看 ggplot2 构建结果和 SVG。含 `source("src/…")` 的命令由对应源码根运行。
2. `order-probe` 下另有 21 份 `chart.R`。例如运行 `python "$E/order-probe/check.py" two grouped combo clip-off clip-safe-off`，逐项看 `diffs`。已有 `r.json` 会复用，比较不同版本须各用全新样本副本。`measure.py two combo` 用生成的两份 SVG 看重叠点中心，`wrongkind.py` 核对 `grouped` 里给线改点形、给点改线型时预判拒绝 `r_trace_style_unsupported`，反过来改正确属性则预判通过。
3. 如需旧版与候选的像素对照，将第二轮的各样本结果目录放到 `order-probe/after-1/`，在 `order-probe` 运行 `python pixels.py after-1 two combo`。有第三轮时把目录置于 `after-2/`，再运行 `python compare-page.py after-2 two clip-on`。`direct-use.py` 需 `after-1` 中的 `two`、`combo`、`mixed`、`guide`。后三个近邻试图 `circle-disjoint`、`plus-disjoint`、`plus-crossing` 只保留了输入，未计入上述 18 份。
4. `alpha-round.R` 的 21–25 号点 × 3 种初始透明度 × 11 次变化曾保留边和面的角色。`ink-blank.R` 的 10 组改色、改透明度和换序已核过。`repeat-key-complete.R` 要从 `14525019b` 取 `src/tavotto/resources/chart_r/r_layer_lines.R`，保留相对路径放在 `$E/final-14525019b/`。旧、新辅助函数开头的两轮重改均与一次编辑的 94 行 SVG 相同。`repeat-key.R` 是简化对照。
5. `opaque-marker.py` 的源码路径断言要求对应检出的目录名含 `final-48464a186`。当时从不透明十字改半透明、同时改为叉号的两例，预览、独立重画、重开的中心像素相同。`ink-empty.py final-f7f4d98ba` 同样要求名称与源码路径一致。空心柱可先跑 `outline-manual.py`，用 `Rscript --vanilla "$E/outline-inspect.R" "$E/probe-data/outline-three/copy.R"` 复核失败，再用 `outline-finish.py` 核对已生成的文件。
6. 旧存档另有一对原生图表对照脚本。按历史版本 1.0.0 至 1.0.3 各自的源码和锁定依赖，从对应源码根运行 `release-make.py <版本号> <输出目录>`，输出目录预建为 `order-probe/releases`。回放用 `release-read.py before` 建基线，再于待比较版本用 `release-read.py after`。当时 4 版各 2 份都通过，原图和片段逐字节相同。脚本捕获单例异常，须数齐 8 个 passed 并检查没有 failure。

这里的内部调用随历史版本变化，未列结果的辅助脚本仅供定位。未保存缓存、真实项目、原始日志、旧机器环境或已被正式提交取代的开发补丁。
