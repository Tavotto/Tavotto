## Canvas style fonts and sizes now reach captured R figures

When a layout follows a canvas style, its font and font size now also apply to the titles, axis titles and tick labels of captured ggplot2 figures, so a mixed Matplotlib and R layout exports to PDF with a single font family. If a named font is not installed, the element keeps its original font and the missing font is reported instead of failing. Legend text is not covered yet.
