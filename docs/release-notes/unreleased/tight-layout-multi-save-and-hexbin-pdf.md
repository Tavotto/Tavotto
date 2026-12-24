---
level: fix
area: export
---
## [en] Automatic margins and hexbin PDFs now match your script

When a script used an automatic tight layout and saved the same figure in several formats, the margins on the canvas could differ from the saved PDF by up to about 2 mm. They now match. With Matplotlib 3.11.0 or 3.11.1, PDFs exported from Tavotto could also lose some cells of a hexbin plot. All cells are now kept.

## [zh] 自动边距与六边形分箱图的 PDF 现在与脚本一致

脚本使用自动紧凑排版，并把同一张图保存为多种格式时，画布上的边距可能与保存的 PDF 相差约 2 毫米，现在两者一致。使用 Matplotlib 3.11.0 或 3.11.1 时，从 Tavotto 导出的 PDF 还可能缺少六边形分箱图的部分格子，现在会完整保留。
