---
level: feature
area: canvas
---
## [en] Open graphs from Origin projects (experimental)

**Open Origin graph…** in the document menu reads OriginPro `.opju` projects. Pick a graph page or a layer, or open all pages at once. Each page becomes an editable chart linked to its worksheet data, where you can change styles, text, legends and data, and the project file is left unchanged. **Compare with Origin page** shows your result beside the page thumbnail stored in the project, or a PNG you choose. The older `.opj` format is not supported.

Not every Origin graph is supported. A page either opens in full, opens with notes on what to check, or does not open and says why. When only some layers of a page can be opened, Tavotto says why the others cannot yet.

Cases that cannot be opened yet include axes drawn inside the graph (for example an x axis at zero), rotated legends, ternary plots colored by point density (the picture stored in the project is still available), histograms and raincloud plots with automatic binning (set a bin width in Origin, save and try again), and some histograms with changed bins or data outside the bin range.

## [zh] 打开 Origin 工程中的图（实验性）

文档菜单中的「打开 Origin 图…」可读取 OriginPro 的 `.opju` 工程，选一张图页或一个图层，也可一次打开全部图页。每张图页在画布上成为关联工作表数据的可编辑图表，可以修改样式、文字、图例与数据，原工程文件保持不变。「对照 Origin 图页」可与工程内的整页缩略图或你提供的 PNG 并排查看。暂不支持旧版 `.opj` 文件。

并非所有 Origin 图都受支持，打开结果分三种：完整打开；打开并提示需要核对的地方；打不开并说明原因。图页中只有部分图层能打开时，会说明其余图层暂时无法打开的原因。

暂时无法打开的情况包括：坐标轴画在图内部（例如横轴位于零处）；图例设了旋转角度；点颜色按密度生成的三元图（仍可使用工程里保存的图片）；使用自动分箱的直方图与雨云图（在 Origin 中指定箱宽并保存后可再试）；部分改过分箱或有数据超出分箱范围的直方图。
