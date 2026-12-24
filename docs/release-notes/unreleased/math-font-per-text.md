---
level: fix
area: canvas
---
## [en] Changing one text's font no longer changes formulas elsewhere

When you changed the font of one label, title or tick set, formulas in other text on the same figure could change font as well, undo did not fully restore them, and exporting again could differ from what was on screen. Each text now keeps its own formula font, and texts with different fonts each use theirs.

## [zh] 修改一处文字的字体不再影响别处的公式

此前修改某个坐标轴标题、图标题或刻度的字体时，同一张图上其他文字里的公式也可能跟着换字体，撤销后不能完全还原，再次导出时可能与屏幕上看到的不一致。现在每处文字的公式字体各自独立，改成不同字体的文字各用各的。
