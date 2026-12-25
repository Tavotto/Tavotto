---
level: improvement
area: data-figure
---
## [en] More Excel table headers are read correctly

In lab-notebook sheets, a row of experimental conditions above the column names (such as "V=150mL, T=20℃, pH=7") was taken as the header. The row below it is now used, and when a sheet holds several such tables you can choose which one to plot. Rows labelled "name" and "unit" in the first column now provide column names and units. A confidence-interval column written as "estimate (lower, upper)" is split into three columns.

## [zh] 更准确地读取 Excel 表头

实验记录类工作表中，列名上方的实验条件行（例如“V=150mL、T=20℃、pH=7”）此前会被当作表头。现在以其下一行作为列名；一张工作表包含多个这样的表格时，可选择要绘制哪一个。第一列标有“name”“unit”的行现在作为列名和单位读取。写成“估计值 (下限, 上限)”的置信区间列会拆分为三列。
