---
level: improvement
area: data-figure
---
## [en] Data to figure reads more tables correctly

Quotation marks in text files exported from R no longer end up in column names. Error columns written in pairs, such as "C2 yield" and "C2-Error", are drawn as error bars. Rows that are names, such as strains or materials, are compared side by side instead of being joined by a line.

## [zh] 「从数据到图」能读对更多表格

R 导出的文本表，列名不再带引号。成对书写的误差列（如「C2 yield」与「C2-Error」）会画成误差棒。每行是一个名称（如菌株、材料）的表，改为并排比较，不再连成折线。
