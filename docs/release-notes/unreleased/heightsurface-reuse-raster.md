---
level: improvement
area: canvas
---
## [en] Faster opening, editing, and export of 3D height-surface charts

Opening, editing, or exporting a 3D height-surface chart used to rasterize the full surface mesh twice in a single render pass (once during layout preparation and once when writing the SVG). Tavotto now reuses the identical rasterized surface when the data, camera, projection, and color mapping have not changed, cutting render time on large 3D surfaces by roughly 25%–40% with byte-for-byte identical visual output.

## [zh] 加快三维高度曲面图的打开、编辑与导出

此前在打开、编辑或导出三维高度曲面图时，同一次渲染会对整张曲面网格重复执行两次完整光栅化（布局准备阶段与写出 SVG 阶段各一次）。现在当曲面数据、相机、投影和色表未变化时，Tavotto 会直接复用同一次光栅化结果，在画面逐字节完全一致的前提下将大型三维曲面图的渲染耗时降低约 25%–40%。
