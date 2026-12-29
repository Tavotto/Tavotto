---
level: fix
area: data-figure
---
## [en] Check shaded error bands before saving a chart

Before saving a trend chart, Tavotto now compares the outline of every shaded error band with the expected values, including the gaps where there are no readings. The filled areas of peak-fitting charts are checked in the same way. A mismatch prevents the chart from being saved.

## [zh] 保存趋势图前核对误差带

保存趋势图之前，Tavotto 现在会核对每条误差带的上下边界，以及没有读数时应断开的位置。分峰图中的填充区域也按同样方式核对。发现不符时会阻止保存这张图。
