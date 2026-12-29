---
level: fix
area: data-figure
---
## [en] Field maps leave unmeasured positions blank

When a whole row or column of positions had no readings, a field map could stretch the neighboring colors across the gap and make it look measured. Those positions now stay blank. If the spacing between positions is irregular, Tavotto draws one point per reading instead of filled cells. Figures created earlier keep their original script; create them again from the data to apply this change.

## [zh] 平面分布图中未测量的位置保持空白

整行或整列位置没有读数时，平面分布图可能把相邻的颜色延伸到空白区域，看起来像是测量过。现在这些位置保持空白。位置间距不规则时，改为每个读数画一个点，不再填充色块。此前生成的图沿用原来的脚本，需要从数据重新生成才会应用这项修复。
