---
level: fix
area: data-figure
---
## [en] Data to figure no longer misstates repeated measurements, merged cells or status logs

When you confirm repeated measurements, means and error bars now count each individual once, however many readings it has. In Excel, a group name is no longer carried past its merged cells; those rows are left out and counted. A daily on/off log is no longer opened as a survival curve, and groups in which every subject is censored are drawn.

## [zh] 「从数据到图」修正重复测量、合并单元格与状态记录的画法

确认重复测量后，均值与误差按个体计算，测量次数多的个体不再占更大权重。Excel 中的组名不再延伸到合并单元格之外，范围外的行不计入并注明行数。逐日的开关状态不再默认画成生存曲线；全部删失的组可以正常绘制。
