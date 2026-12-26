---
level: improvement
area: canvas
---
## [en] Faster in-figure editing for log-scale matplotlib figures

Editing figures with standard matplotlib logarithmic axes (`ax.set_xscale("log")` or `ax.set_yscale("log")`) previously ran a full pixel rasterization during the layout pass before generating SVG. Dense log-scale plots (such as colored scatter plots and mesh plots) now skip the disposable layout rasterization while producing byte-identical SVG and manifest output, without changing PNG adoption restrictions.

## [zh] 对数坐标轴图表的图内编辑重绘更快

编辑使用标准 matplotlib 对数坐标轴（`ax.set_xscale("log")` 或 `ax.set_yscale("log")`）的图表时，生成 SVG 前的布局阶段此前仍会完整光栅化整张图。现在密集对数图（如着色散点图与热网格）会在布局阶段跳过一次性像素绘制，输出 SVG 与清单逐字节一致，同时保持既有的 PNG 准入限制不变。
