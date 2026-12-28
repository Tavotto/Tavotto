---
level: fix
area: data-figure
---
## [en] Check the ends of error bars before saving a chart

A chart could pass the check on its central values even if some error bars had been assigned to the wrong points. For supported comparison, distribution and trend charts, Tavotto now checks both ends of each error bar against the expected values in the same panel. A mismatch prevents the chart from being saved.

## [zh] 保存数据图前核对误差棒的两个端点

如果误差棒对应了错误的数据点，原先只核对中心值时可能发现不了。现在，受支持的比较图、分布图和趋势图还会核对每条误差棒的两个端点，确认它们符合该面板的预期数值。发现不符时，Tavotto 会阻止保存这张图。
