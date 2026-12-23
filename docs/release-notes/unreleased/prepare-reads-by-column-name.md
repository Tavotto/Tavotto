---
level: fix
area: data-figure
---
## [en] “Prepare data with AI” is less likely to leave out columns

For Excel tables with grouped or merged headings, the assistant now reads columns by their names, and the prepared table is compared with the original. If numbers appear to be missing, the assistant is asked to correct the script before finishing; any that are still missing are pointed out below its summary. If the plot the assistant suggests cannot be drawn, Tavotto now offers its own suggestions instead of none.

## [zh] 「让 AI 整理数据」更不容易漏掉数据列

对于表头分组或合并的 Excel 表，助手现在按列名读取数据；整理后的表还会与原表核对，发现疑似缺少的数时，会先让助手修正再完成；仍未放入的数会在总结下方提示位置。助手建议的画法无法绘制时，现在会改为提供 Tavotto 自己的备选图，不再没有图可选。
