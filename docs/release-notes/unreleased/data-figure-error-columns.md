---
level: fix
area: data-figure
---
## [en] Error bars are drawn from the matching columns of summary tables

In tables with multi-row headers, a standard deviation or SEM column was often not matched to its mean column, so the figure was drawn without error bars. These columns are now matched. In a summary table with a text name column, where every numeric measurement has its own error column, the measured values are also no longer chosen as the X axis by default: the names go on the X axis. You can still pick a numeric column as X yourself.

## [zh] 汇总表的误差列可以正确用作误差棒

此前，表头分为多行时，标准差或 SEM 列常常无法与对应的均值列配对，画出的图缺少误差棒。现在可以正确配对。对于带有文字名称列、且每个数值测量列都有各自误差列的汇总表，测量值也不再默认用作横轴，而是以名称作为横轴。您仍可以自行选择数值列作为横轴。
