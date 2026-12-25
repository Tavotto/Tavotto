---
level: fix
area: canvas
---
## [en] Undo restores individually styled tick marks

If a script gave a tick mark its own length, width or direction, undoing an axis-wide edit used to erase that styling. Each tick mark now returns to its original appearance.

## [zh] 撤销后，单独设过样式的刻度线会原样恢复

脚本单独改过某条刻度线的长度、线宽或方向时，修改整条轴再撤销，以前会丢掉那一条的样式。现在每条刻度线都会恢复成脚本画出的样子。
