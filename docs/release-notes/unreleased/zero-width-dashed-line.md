---
level: fix
area: canvas
---
## [en] A dashed style on a zero-width line no longer breaks the figure

With matplotlib 3.10 or earlier, choosing a dashed, dash-dot or dotted style for a line or shape outline whose width is 0 (for example a markers-only series) made both the preview and the export of the whole figure fail. The figure now renders, the chosen style is kept, and it appears once the width is raised above 0.

## [zh] 线宽为 0 的线条改成虚线后，整张图不再报错

使用 matplotlib 3.10 及更早版本时，给线宽为 0 的曲线或色块边框（例如只画数据点的系列）选择虚线、点划线或点线，整张图的预览和导出都会失败。现在图能正常画出，所选线型保留，线宽调到 0 以上时即显示出来。
