---
level: fix
area: export
---
## [en] Selecting SVG no longer fails the PDF and PNG of some figures

With more than eight figures in a project, exporting with SVG selected could fail some figures
entirely: no PDF and no PNG either, and exporting again failed the same ones. Those figures are now
exported in every selected format. If an SVG still cannot be produced, only the SVG is reported as
failed.

## [zh] 勾选 SVG 不再导致部分图的 PDF 和 PNG 一起导出失败

项目中超过八张图时，勾选 SVG 导出可能出现部分图整张失败（PDF、PNG 也没有生成），再次导出仍是同一批。现在这些图按所选格式正常导出；
确实无法生成 SVG 时，只有 SVG 一项报告失败。
