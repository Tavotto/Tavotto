# 在 Illustrator 核对机理图

这套检查覆盖一张图从 SVG 落成画布对象，到导出带活字的 SVG，再用 Illustrator 打开的过程。对比时保留同一份输入和页面尺寸，记录 Tavotto 版本、导出设置、操作系统、Illustrator 版本及字体替换提示。测试用品只用自制的示意图。

## 先核对落图和导出

在仓库根目录准备开发依赖和批准字体。下面这几项不需要启动 Illustrator。

```sh
.venv/bin/python scripts/fetch_fonts.py --check
.venv/bin/python -m pytest tests/test_draw_anchors.py tests/test_drawing_illustrator.py tests/test_drawing_ink.py tests/test_prop_drawclean.py
node --test scripts/dev/illustrator_probe.test.mjs
```

1. `test_draw_anchors.py` 在页面毫米上双向量轮廓，检查重复接缝、椭圆、波形、真实尖角和非均匀细分的 Bézier 曲线。另看手柄是否共线。
2. `test_drawing_illustrator.py` 经由画布方案、导出图层、页面编译和 SVG 写入器，读取最终文件。检查嵌套结构、重复实例、单成员组、中文字名、箭头、渐变和上下标。先确认没有因缺字体而跳过。
3. `test_drawing_ink.py` 核对字是否出界、被盖住、与线重叠或严重缺少对比。复杂底图和公式交给人工检查。
4. Node 用模拟的 Illustrator 对象检查探针的只读性和输出字段。它不调用 Adobe 的导入器。

## 在 Adobe Illustrator 中读结构

用 Tavotto 导出 SVG，文字选可编辑文字。建议透明页面，避免把纸色当作额外图形。第一次手动打开一份副本，记录任何替换和字体提示，然后关闭副本。探针会抑制打开提示，不代替这一步。

macOS 可从终端使用 AppleScript。把下面两个路径换成绝对路径，先在一张自制样稿上运行。脚本拒绝读取已打开的同名文件，只关闭本次打开的文档且不保存。去掉第二个参数 `"anchors"` 可仅统计各轮廓。

```sh
osascript -e 'tell application "Adobe Illustrator" to do javascript file "/absolute/path/illustrator_probe.jsx" with arguments {"/absolute/path/drawing.svg", "anchors"}'
```

Windows 可经 Illustrator 的 COM ExtendScript 接口传入同样的参数。保存输出 JSON 时注意文字内容和组名也在里面。文件若含未发表信息，只在本地查看。碰到 `error` 或 `warning` 的条目逐条核查，不计作通过。

| 字段 | 怎么读 |
| --- | --- |
| `layers / sublayers / items / children` | 逐层看能否点到独立的实体、图例和引线。父组和复合路径内的对象只数一次。 |
| `type / clipped / name` | 审核是否有多余剪切组、丢失的名字、栅格、置入或非原生对象。 |
| `contents / fonts / shifted_runs` | 检查标签仍为文字、字体和上下标。分成几个文字对象的上下标需要人工核对相对位置。 |
| `points / anchorCount` | `points` 为旧字段，复合路径始终为 -1。统计用 `anchorCount`，即所有子路径的点数之和。 |
| `contours[].closed / count / anchors` | 检查每条轮廓的闭合与点数。详细模式的 `anchor`、`left`、`right` 为文档中的绝对点坐标，单位 pt。`smooth` 来自 Illustrator 的点类型。 |
| `gradients / fill` | 前者为文档中的渐变数量，后者为对象实际使用的填充类型。仍需看色标和透明度。 |

## 直接选择和修改

| 样例 | 选中并做一次修改 | 验收 |
| --- | --- | --- |
| 命名实体与两个同源实例 | 移动第二个实例，单独换高光颜色，再撤销 | 第一实例不动，标签随实体，组可在图层面板辨认。 |
| 椭圆、开口波形和多边形 | 白箭头逐个选中端点和峰谷，拖动一个手柄 | 120 点椭圆示例在四个轴向极值编辑，波形保留两端和峰谷。折角不圆化，首尾无多余缝点。 |
| 空腔与独立轮廓 | 改内孔大小和外框描边 | 孔仍然通透，互不相连的实体可以独立选中。 |
| 文字、上下标与箭头 | 修改一个字母，移动整个箭头再改杆宽 | 文字可直接输入，尖端和箭杆一起移动，方向没有改变。 |
| 色带与文字底衬 | 修改一个色标，拖动遮挡片 | 渐变仍可编辑，层级、透明度和线条遮挡符合原意。 |

合并密集采样段前先固定转角、端点和峰谷。新段按每个子区间的四个 Bézier 控制点核对，拟合阶段容差上限为 0.04 mm。这个数不覆盖之前就有的合缝、手柄对齐、画布舍入、箭头接合和第三方导入器。无法确认时留原曲线，仍然过密的对象会进入审图提示。没有为整图设置统一点数上限。

真实验收要在打开后操作并核对结果。导出文件中的 `M / C / Z` 命令数、模拟脚本测试和其他矢量编辑器的结果都不能代替 Illustrator 的实际锚点数。
