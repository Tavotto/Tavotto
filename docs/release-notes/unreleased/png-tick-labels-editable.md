---
level: fix
area: figure-editing
---
## [en] PNG figures with custom tick labels can be edited

PNG figures whose script names its ticks with matplotlib's `ax.set_xticks(ticks, labels)`, common in bar and box plots, were refused for in-figure editing. They can now be opened and edited.

## [zh] 自定义刻度文字的 PNG 图可以编辑了

脚本用 matplotlib 的 `ax.set_xticks(ticks, labels)` 写刻度文字时（柱形图、箱线图很常见），生成的 PNG 此前无法进入图内编辑。现在可以正常打开和修改。
