---
level: improvement
area: pro
---
## [en] Keep panel letters in titles when arranging a figure

Auto layout recognizes complete sequences of left-aligned subplot titles such as “(a) Signal” and “(b) Response”. It keeps the titles with their axes and avoids adding a second set of letters. When combining scripts, page numbering changes only the letter in each title. Data labels and arrow annotations stay with their points.

When exporting the edited Python script, Tavotto can write the new letters back to subplot titles and figure text. It can also move labels made with Matplotlib’s `annotate`. Check the export summary for any changes that still need the project, including adjustments to the figure size or subplot positions.

If a figure cannot fit a single column or the current page width, you can try the next wider column in the publication profile. The button shows its width in millimeters. The change applies once and can be undone in one step. If a plot area ends up rather small, the message names the figure.

## [zh] 组图时保留脚本标题里的序号

一键排版能认出「(a) 信号」「(b) 响应」这类成套的左对齐子图标题，标题随坐标轴移动，不再重复加序号。多份脚本合排时，整页编号只改标题里的序号字母。数据点旁的字母和箭头注释仍留在原位。

导出改过的 Python 脚本时，子图标题和整图文字里的新序号也能写回去。用 Matplotlib 的 `annotate` 写的序号也能移动。图幅、子图位置等仍需在项目里保留的调整，请查看导出摘要。

单栏或当前页宽放不下时，可以在提示中选择规范里更宽的一档。按钮会写明宽度，点击后只对这次排版生效，一次撤销即可恢复。绘图区偏小时，提示会点名是哪张图。
