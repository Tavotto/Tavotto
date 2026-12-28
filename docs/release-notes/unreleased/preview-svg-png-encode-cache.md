---
level: improvement
area: canvas
---

## [en] Faster repeated edits on heatmaps and large hybrid figures
Preview SVG rendering now caches inline PNG-encoded raster layers when the underlying pixel buffer has not changed, speeding up repeated edits to labels, colors, and layout on `imshow` heatmaps and hybrid-rasterized plots without changing final exports.

## [zh] 热图与大型混合预览图的重复编辑更快
预览 SVG 渲染现在会在底层像素未变化时复用内联位图层的 PNG 编码结果，加速在 `imshow` 热图与混合光栅化图上重复修改文字、颜色和布局的响应速度，同时不影响最终导出结果。
