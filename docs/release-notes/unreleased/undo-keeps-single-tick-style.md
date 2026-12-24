---
level: fix
area: canvas
---
## [en] Undo restores individually styled tick labels

When a script styled one tick label on its own, changing the color, font, size or rotation of the whole axis and then undoing it gave every label the first label's style. Undo now restores each label exactly as the script drew it, including on colorbars.

## [zh] 撤销后，单独设置过样式的刻度文字会原样恢复

脚本为某一个刻度文字单独设置过颜色、字体、字号或旋转角度时，修改整条轴的同一项再撤销，此前所有刻度都会变成第一个刻度的样式。现在每个刻度文字都会恢复为脚本原本的样子，色条的刻度也是如此。
