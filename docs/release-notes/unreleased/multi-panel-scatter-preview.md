---
level: improvement
area: canvas
---
## [en] Multi-panel scatter plots with varying marker sizes open and refresh faster

A figure with several scatter panels, each with thousands of markers of different sizes, was drawn twice before its preview appeared. Tavotto now recognizes these figures in advance and draws the preview once. In such figures, some panels may be shown as images in the preview; they remain editable, and vector exports are unchanged.

## [zh] 多子图、标记大小不一的散点图，打开和刷新更快

此前，如果一张图包含多个散点子图，且每个子图有数千个大小不一的标记，预览需要绘制两遍才能显示。现在 Tavotto 会提前识别这类图，只绘制一遍。这类图的部分子图在预览中可能以位图显示，仍可照常编辑，导出的矢量文件不受影响。
