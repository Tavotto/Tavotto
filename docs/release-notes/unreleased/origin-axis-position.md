---
level: fix
area: canvas
---
## [en] Origin graphs with an axis placed inside the plot are no longer drawn wrongly

In some Origin projects, such as a graph with negative data whose horizontal axis crosses at zero, Tavotto drew the axis along the edge of the plot. Such a page is now refused with a message instead of being shown differently from Origin.

## [zh] 坐标轴画在图内部的 Origin 图不再被画错

有些 Origin 工程把坐标轴画在图的内部（例如数据含负数、横轴位于零处），此前打开后横轴会被画在绘图区边缘。现在遇到这类图页会提示无法打开，不再显示与 Origin 不一致的结果。
