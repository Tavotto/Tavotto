---
level: improvement
area: pro
highlight: true
---
## [en] Auto layout keeps the design of multi-panel figures

Auto layout now respects a figure that already contains several subplots, such as one drawn with AI. Rows with different column widths keep their proportions, panel letters line up, and shared axis titles stay centered. Very large figures are scaled down as a whole first, so text and lines keep their relative sizes. When you arrange several such figures together, the subplots inside each one are tidied as well, and figures you did not select are never covered. If the layout is already tidy, nothing is changed and Tavotto tells you so.

## [zh] 一键排版会保留多子图原有的布局

对本身已有多个子图的图（例如用 AI 画好的组图），「一键排版」现在会尊重原来的设计：各行宽窄不同的布局保持原比例，子图序号对齐，共用的轴标题保持居中。尺寸很大的图会先整体等比缩小，文字与线条的相对大小不变。几张这样的图一起排时，每张图内部的子图也会一并整理，并且不会盖住没有选中的图。版面已经整齐时，不作任何改动，并会提示「版面已经整齐，未作改动」。
