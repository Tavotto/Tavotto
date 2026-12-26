---
level: fix
area: export
---
## [en] Unedited figures with non-embedded fonts export correctly

If a script saved its PDF with matplotlib's `pdf.use14corefonts` setting and you exported the figure without editing it, characters such as α or the minus sign could appear as "?". Tavotto now redraws these figures from the script before exporting, so the fonts are embedded and the file matches the canvas.

## [zh] 未修改过的图也会嵌入字体后再导出

如果脚本保存 PDF 时开启了 matplotlib 的 `pdf.use14corefonts` 设置，且图未经修改就直接导出，α、负号等字符可能显示为「?」。现在导出前会用脚本重新绘制这类图，字体完整嵌入，文件与画布保持一致。
