## Canvas style fonts and sizes now reach captured R figures

When a layout follows a canvas style, its font and font size now also apply to the titles, axis titles and tick labels of captured ggplot2 figures, and an R figure can use any installed font by name. Exporting a mixed Matplotlib and R layout to PDF then embeds a single font family instead of Helvetica and Times next to Times New Roman. If a named font is not installed on the machine, the element keeps its original font and the render reports the missing font instead of failing. Legend text is not covered yet.
