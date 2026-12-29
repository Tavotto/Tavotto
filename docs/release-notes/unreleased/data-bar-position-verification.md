---
level: fix
area: data-figure
---
## [en] Check where bars are drawn before saving

Before saving a bar chart or histogram, Tavotto now checks the position and width of every bar, in addition to its height. A mismatch prevents the chart from being saved.

## [zh] 保存柱状图和直方图前核对柱的位置

保存柱状图或直方图之前，Tavotto 现在除了高度，还会核对每根柱的位置和宽度。发现不符时会阻止保存这张图。
