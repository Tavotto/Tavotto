---
level: fix
area: canvas
---
## [en] Text in data-linked charts no longer changes font while editing

In charts made by linking data to an SVG figure, text could switch to another font during editing if the computer did not have the chart's font. It then took up a different width, so subscripts such as H₂O showed a gap and longer legends could be cut off. Editing now uses the same font as the canvas and the exported file.

## [zh] 编辑关联数据的图表时，文字字体不再改变

为 SVG 图关联数据后得到的图表，如果电脑上没有图中所用的字体，编辑时文字会换成其他字体，宽度也随之改变：H₂O 这类下标后会多出空白，较长的图例可能显示不全。现在编辑时使用的字体与画布和导出文件一致。
