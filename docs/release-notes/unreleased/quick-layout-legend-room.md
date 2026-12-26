---
level: fix
area: pro
---
## [en] Auto layout makes room for legends

When a legend covered the data and the figure had no spare space above the axes, auto layout often fell back to one long column or could not finish. It now moves the legend above the axes and makes the figure taller to fit, so the multi-column layout is kept. The entries go in a single row when they fit. Plots are also no longer stretched when the number of columns is adjusted automatically.

## [zh] 「一键排版」会为图例留出位置

图例压住数据、图的上方又没有空余时，「一键排版」以前常常只能排成很长的一列，或无法完成。现在会把图例移到坐标轴上方，并相应加高图片，保留多列排版。一行放得下时，图例会横向排成一行。自动调整列数时，图也不会再被拉变形。
