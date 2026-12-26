---
level: fix
area: export
---
## [en] Exporting the edited script works after moving text in a plot

If you moved text placed at a data position, such as a number above a bar, exporting the edited script could fail when the axis limits were set automatically by matplotlib. The new position is now written to the script correctly.

## [zh] 移动图中文字后，可以正常导出修改后的脚本

移动按数据位置放置的文字（例如柱子上方的数字）后，如果坐标范围由 matplotlib 自动确定，导出修改后的脚本可能会失败。现在新位置会正确写入脚本。
