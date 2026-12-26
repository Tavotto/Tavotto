---
level: fix
area: canvas
---
## [en] PNG figures with standard colorbars can enter source-backed editing

PNG heatmaps and colored scatter plots created with matplotlib's standard `fig.colorbar(...)` were previously refused for in-figure editing and also missed the fast layout path during edits. Standard colorbars are now recognized so they route into source-backed editing and skip redundant layout rasterization, while custom or modified colorbars remain refused.

## [zh] 带标准色条的 PNG 图可以进入来源驱动编辑

使用 matplotlib 标准 `fig.colorbar(...)` 绘制的热图或着色散点图，生成的 PNG 此前无法进入图内编辑，在编辑重绘时也无法走快速布局路径。现在系统能够识别标准色条，按来源驱动策略打开编辑并跳过布局期重复光栅化，自定义或被篡改的色条仍会保持拒绝。
