---
level: fix
area: data-figure
---
## [en] Data to figure no longer misstates repeated measurements, merged cells or status logs

When you confirm repeated measurements, means and error bars now count each individual once, however many readings it has. In Excel, a group name is no longer carried past its merged cells; those rows are left out and counted. A survival curve is now suggested first only when a column, sheet, file or title says survival or lifespan, so daily on/off logs are no longer opened as one. Groups in which every subject is censored are drawn.

## [zh] 「从数据到图」修正重复测量、合并单元格与状态记录的画法

确认重复测量后，均值与误差按个体计算，测量次数多的个体不再占更大权重。Excel 中的组名不再延伸到合并单元格之外，范围外的行不计入并注明行数。仅当列名、工作表名、文件名或标题写明生存或寿命时，才默认画生存曲线，逐日的开关状态不再误画；全部删失的组可以正常绘制。
