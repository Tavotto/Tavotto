---
level: fix
area: interface
---
## [en] Clicking a panel badge info button now opens its explanation

The info button ("About this badge") on a canvas panel badge previously showed no visual feedback when clicked or activated from the keyboard, relying only on a delayed hover tooltip. Clicking or pressing Enter or Space now opens an explanation popover without clearing panel selection or triggering a redraw, and closes with Escape or an outside click.

## [zh] 点击画布面板上的「角标说明」按钮现在会弹出说明气泡

此前点击或用键盘激活画布面板角标右侧的「角标说明」按钮时没有视觉反馈，只能靠鼠标悬停等待系统提示。现在点击或按键都会直接弹出说明气泡（按 `Esc` 或点击外部关闭），且不会取消面板选中或误触发重新生成。
