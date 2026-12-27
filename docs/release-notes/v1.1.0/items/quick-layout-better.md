---
level: improvement
area: pro
---
## [en] Auto layout respects your existing design

Multi-panel figures keep their relative row widths, with panel labels aligned, and tidy ones are left alone. Numbers above bars move clear of error bars, and several figures can use more columns to stay within a journal’s maximum height. It no longer reports that figures changed when they had not. When a legend covers the data and there is no room above the axes, it moves the legend up and makes the figure taller to keep the columns, and plots are no longer stretched when the column count is adjusted. Figures whose scripts already draw (a), (b) letters now combine too: the letters stay with their panels, the whole page is numbered in order without repeats, cramped layouts use fewer columns, and your scripts are not changed.

## [zh] 「一键排版」更尊重原有布局

多子图保留原有宽窄比例并对齐序号与轴标题，整齐时不改动；柱顶数字避开误差棒；多图时可按期刊最大图高增加列数。同时修复了没改过却提示「图形已发生变化」的问题。图例压住数据且上方没有空余时，把图例移到坐标轴上方并加高图片，保留多列排版；自动调整列数时图不再被拉变形。脚本里已写好 (a)(b) 序号的多子图现在也能一起排版：序号跟着各自的子图移动，整页按顺序连续编号、不再重复，子图过挤时自动减少列数，脚本不会被改动。
