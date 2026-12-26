---
level: improvement
area: export
---
## [en] Keep the subplot layout when rerunning an edited Python script

Exporting an individual figure can now include the figure size and subplot positions together in the edited Python script. This also works for many scripts that use automatic spacing or crop the margins when saving. The export summary lists any changes that still need the project.

This includes resizing a shared line legend, preserving colorbar extensions and scaling ticks on 3D axes without changing the view.

Scripts that save to `Path(__file__).with_suffix(".pdf")` now apply the edits under the new filename. When you also export a PDF, the script uses the same font embedding and image resolution for that layout, unless the save call specifies its own resolution.

## [zh] 运行导出的 Python 脚本时保留子图排版

单独导出一张图时，现在可以把图幅和子图位置一起写进修改后的 Python 脚本。常见的自动调整间距、存图时裁去留白等写法也能保留排版。仍需在项目里保留的改动会列在导出摘要中。

共用的折线图例可以随排版缩放，色条可以保留原有的延伸端，三维图的刻度样式也能随图幅调整，视角保持不变。

用 `Path(__file__).with_suffix(".pdf")` 保存图片的脚本，换成导出文件名运行时也能应用修改。同时导出 PDF 时，脚本会为这组排版沿用相同的字体嵌入方式和图像分辨率。存图时明确指定的分辨率仍然有效。
