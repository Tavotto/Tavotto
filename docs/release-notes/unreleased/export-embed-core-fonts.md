---
level: fix
area: export
---
## [en] Exported PDFs now always embed their fonts

Some scripts turn on matplotlib's `pdf.use14corefonts` setting. PDFs exported from such figures did not embed their fonts, and characters such as α or the minus sign could turn into "?". Tavotto now embeds the fonts when exporting these figures, so the file matches the canvas. Your script is not changed.

## [zh] 导出的 PDF 现在始终嵌入字体

有些脚本开启了 matplotlib 的 `pdf.use14corefonts` 设置，这类图导出的 PDF 没有嵌入字体，α、负号等字符还可能变成「?」。现在导出时会自动嵌入字体，文件与画布保持一致。您的脚本不会被修改。
