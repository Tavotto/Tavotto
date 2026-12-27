---
level: fix
area: canvas
---
## [en] PNG figures with standard linear-scale colorbars can enter source-backed editing

PNG figures that use matplotlib's standard `fig.colorbar(...)` on a linear color scale (such as `imshow`, `pcolormesh`, or colored scatter plots without custom layout engines) were previously refused for in-figure editing and missed the fast layout path during edits. They now route into source-backed editing and skip redundant layout rasterization. Colorbars using non-linear or discrete norms (such as `LogNorm`, `BoundaryNorm`, `TwoSlopeNorm`, or `CenteredNorm`), `contour`/`contourf`, `hexbin`, `inset_axes`/`axes_grid1`, `constrained_layout`, minor ticks (`minorticks_on`), or custom `Colorbar` subclasses remain refused.

## [zh] 带标准线性色阶色条的 PNG 图可以进入来源驱动编辑

使用 matplotlib 标准 `fig.colorbar(...)` 且为线性色阶的 PNG 图（例如不使用特殊布局引擎的 `imshow`、`pcolormesh` 或着色散点图）此前无法进入图内编辑，在编辑重绘时也无法走快速布局路径。现在这类图表会按来源驱动策略打开编辑，并在布局阶段跳过重复光栅化；使用非线性或分段归一化（如 `LogNorm`、`BoundaryNorm`、`TwoSlopeNorm`、`CenteredNorm`）、`contour`/`contourf`、`hexbin`、`inset_axes`/`axes_grid1`、`constrained_layout`、次刻度（`minorticks_on`）或自定义 `Colorbar` 子类的色条仍保持拒绝。
