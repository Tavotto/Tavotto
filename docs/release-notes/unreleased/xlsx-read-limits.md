---
level: improvement
area: data-figure
---
## [en] Large Excel workbooks are read instead of being refused

Excel files larger than 5 MB, with more than 100,000 rows, or with many embedded charts were refused as too large, even when the computer could easily read them. The limit now follows the computer's memory, so such workbooks are read normally. A workbook that is still too large for the computer is refused with a message suggesting to save it as CSV, which can be read up to 500 MB.

## [zh] 可以读取较大的 Excel 工作簿

此前，超过 5 MB、超过 10 万行或内嵌图表较多的 Excel 文件会因过大而被拒绝，即使电脑完全可以读取。现在上限按电脑内存计算，这类工作簿可以正常读取。如果工作簿仍然超出电脑的能力，会提示您另存为 CSV，CSV 最大可读取 500 MB。
