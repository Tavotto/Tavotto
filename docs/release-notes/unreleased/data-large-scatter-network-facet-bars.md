---
level: fix
area: data-figure
---
## [en] Complete points, separate network edges, and full bars in generated charts

- Scatter charts from very large tables no longer lose most of the data when rows cycle through wells or channels in order. Points are now sampled evenly across the table.
- In network charts, edges that run in both directions between the same two nodes are drawn as two separate curves instead of covering each other.
- In bar charts split into panels, tall bars are no longer cut off, and error bars that extend below zero are shown in full.

Before saving, Tavotto also checks that category names, logarithmic axes, and the stated type of error bar match the data. Charts you have already created do not change until you generate them again.

## [zh] 修复数据出图中散点缺失、网络图连线重合和柱被截断的问题

- 用很大的表格画散点图时，如果各行按孔位或通道依次循环记录，图上不会再缺少大部分数据。现在会在整张表中均匀取点。
- 网络图中，两个节点之间方向相反的两条连线会分开绘制，不再互相遮挡。
- 分成多个子图的柱状图中，较高的柱不会再被截断，延伸到 0 以下的误差线也会完整显示。

保存图表之前，Tavotto 还会核对类别名称、对数坐标轴和标明的误差类型是否与数据一致。已经生成的图表不会自动改变，重新生成后生效。
