---
level: fix
area: pro
---
## [en] Auto layout handles figures that already have (a), (b) letters

Combining several multi-panel figures whose scripts already draw (a), (b) letters often failed. The letters now stay with their panels as sizes change, and when panels would get too cramped, auto layout uses fewer columns.

## [zh] 「一键排版」可以排好自带 (a)(b) 序号的图

脚本里已经写好 (a)(b) 序号的多子图，几张一起排时以前常常无法完成。现在序号会跟着各自的子图移动；子图过挤时，会自动减少列数。
