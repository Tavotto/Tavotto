---
level: fix
area: canvas
---
## [en] Figures can be written back after a legend change is undone

If a script adjusted its legend after creating it, for example the line spacing or padding, changing the legend's size, columns or spacing in Tavotto and then undoing it left the legend slightly different from the original. Writing the figure back was then refused. Undo now restores the script's legend exactly, and changing the legend keeps the line spacing set in the script.

## [zh] 撤销图例修改后可以正常写回原图

如果脚本在创建图例后又调整过行距或边距，在 Tavotto 中修改图例的字号、列数或间距再撤销，图例会与原来略有差别，随后写回原图会被拦下。现在撤销后图例与脚本原样完全一致；修改图例时，也会保留脚本设置的行距。
