---
level: fix
area: export
---
## [en] Exports match the canvas

Fonts are embedded even with `pdf.use14corefonts`, layouts with gradients export, scripts export after you move text, and tight-layout margins and hexbin cells now match. Figures saved with that setting and exported without edits are redrawn from the script first, and exporting a layout built from several scripts no longer reports edits you did not make.

## [zh] 导出结果与画布一致

开启 `pdf.use14corefonts` 的图也嵌入字体；含渐变的排版可正常导出；移动过文字后可导出脚本；紧凑排版边距与六边形分箱图不再有偏差或缺格。开启该设置、未经修改就导出的图，先用脚本重画再导出；导出由多个脚本组成的排版时不再误报「已修改」。
