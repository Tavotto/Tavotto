---
level: improvement
area: data-figure
---
## [en] More tables read correctly

Tavotto now handles headers below experiment-condition rows, merged group names, a row of time points or doses under group names, error columns under group headers, estimate-with-interval cells, unlabeled row headers and unit rows. Column names from text files exported by R no longer carry quotation marks, error columns written in pairs such as "C2 yield" and "C2-Error" are drawn as error bars, and rows that are names, such as strains or materials, are compared side by side instead of joined by a line. Large Excel files are limited by your computer’s memory rather than fixed caps; beyond that you are asked to save as CSV, up to 500 MB.

## [zh] 更多表格可以直接读取

现可识别实验条件行下的表头、合并组名、组名下的时间点或剂量行、分组表头下的误差列、置信区间写法、无列名的行首标签及单位行。R 导出的文本表列名不再带引号；成对书写的误差列（如「C2 yield」与「C2-Error」）画成误差棒；每行是一个名称（如菌株、材料）的表改为并排比较，不再连成折线。大型 Excel 按电脑内存读取，超出时提示另存为 CSV（最大 500 MB）。
