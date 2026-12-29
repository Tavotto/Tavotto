---
level: fix
area: r
---
## [en] R figures open at the size set in the script

When a script sets its own figure size, for example `ggsave(width = 12.2, height = 6.5)`, “Run in R” now uses that size, including sizes held in variables or passed through functions. Before, it always used the column width of the current page, so a large figure could come out with oversized text and a squashed plot area. You can still change the width and height before running.

## [zh] R 图按脚本里写的尺寸打开

脚本自己写了图幅时（例如 `ggsave(width = 12.2, height = 6.5)`），「用 R 运行」现在会按这个尺寸打开，尺寸写在变量里或经函数传入时同样适用。以前一律按当前版面的单栏宽填写，较大的图因此会文字过大、绘图区被压扁。运行前仍可自行修改宽度和高度。
