---
level: fix
area: export
---
## [en] Exports match the canvas

With `pdf.use14corefonts` on, exported PDFs now embed fonts (an unedited figure is redrawn from its script first). Layouts with gradients export to PDF, scripts can be exported after you move text in a figure, and tight-layout margins and hexbin cells now match. Exporting a layout built from several scripts no longer reports edits you did not make, and a reopened exported script lists the formula font actually used. Figures whose script you ran in Tavotto, once edited and saved, no longer export to PDF with Type 3 fonts, which some journals reject; if opened in the current session, their SVG text stays editable too. For figures saved by an earlier version, the PDF font fix applies after one more edit and save.

## [zh] 导出结果与画布一致

开启 `pdf.use14corefonts` 的图，导出的 PDF 现在也嵌入字体（未做修改的图会先用脚本重画）；含渐变的排版可正常导出 PDF；移动过图中文字后可以导出修改后的脚本；紧凑排版边距与六边形分箱图不再出现偏差或缺格；导出由多个脚本组成的排版时不再误报「已修改」；重新打开导出的脚本后，属性栏显示实际使用的公式字体。在 Tavotto 中运行过脚本的图，改过并保存后，导出的 PDF 不再嵌入部分期刊不接收的 Type 3 字体；本次打开过的图，导出的 SVG 文字也仍可编辑。旧版本保存过的图，再改一次并保存后即可获得 PDF 字体这项修复。
