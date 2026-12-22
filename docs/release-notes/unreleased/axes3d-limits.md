---
level: feature
area: canvas
---
## [en] 3D plots: set the X, Y and Z axis ranges

Selecting a 3D axes now shows the axis range fields for X, Y and Z under the view angle, the same way 2D axes do. Typing new minimum and maximum values changes the range right away, undo returns the axis to its automatic range, and saving changes back to your script writes them as `set_xlim`, `set_ylim` and `set_zlim`. Log scale and axis reversal for 3D axes are not offered.

## [zh] 三维图可设置 X、Y、Z 坐标轴范围

选中三维坐标区后，视角下方会显示 X、Y、Z 的坐标轴范围，用法与二维坐标轴相同。输入新的最小值和最大值后立即生效；撤销会恢复自动范围；把修改保存回脚本时，会写为 `set_xlim`、`set_ylim` 和 `set_zlim`。三维坐标轴暂不支持对数刻度和反转。
