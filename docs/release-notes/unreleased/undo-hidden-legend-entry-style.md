---
level: fix
area: canvas
---
## [en] Undo fully restores legend entries that were edited while hidden

Changing the marker, color or line style of a hidden legend entry and then undoing everything could leave the entry with the edited style instead of the script's own. Undo now restores the entry exactly as the script drew it.

## [zh] 隐藏的图例项改过样式后，撤销会完整恢复

图例项处于隐藏状态时修改它的标记、颜色或线型，再全部撤销，此前该图例项可能仍保留修改后的样式。现在撤销后会恢复为脚本原本的样子。
