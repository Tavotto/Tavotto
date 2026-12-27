---
level: fix
area: canvas
---
## [en] Canvas editing fixes

Dragging an edge while an image loads no longer crops it, double-clicking text works in narrow windows, recovery drafts keep updating during continuous editing, imported SVGs keep corners, line caps and line breaks, and recompute errors appear in your language. PNG figures whose script sets tick labels with `ax.set_xticks(ticks, labels)`, common in bar and box plots, can now be edited. Large or hollow data points select their line when clicked, and points that follow the line color change with it. Changing the font size of a rotated label now keeps its aligned edge in place, so it stays with its leader line; projects saved by an earlier version open with labels where that version showed them.

## [zh] 画布操作的几处修复

图片载入中拖边不再变成裁剪；窄窗口双击图内文字可打开快捷编辑；持续编辑时恢复稿及时更新；导入 SVG 保持圆角、线端与换行；重算失败用界面语言说明原因；脚本用 `ax.set_xticks(ticks, labels)` 写刻度文字的 PNG 图（柱形图、箱线图常见）可以进入图内编辑；点击较大或空心的数据点可选中所在曲线，改曲线颜色时跟随该颜色的数据点同步变化。放大或缩小旋转标注的字号时，文字框的对齐点留在原位，标注仍对准引线；打开旧版本保存的项目时，标注仍在原版本显示的位置。
