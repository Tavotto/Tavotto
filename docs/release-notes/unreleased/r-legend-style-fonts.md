## Canvas style fonts and sizes now reach R figure legends

When a layout follows a canvas style, its font and font size now also apply to the legend titles and entries of captured ggplot2 figures, so a mixed Matplotlib and R layout exports to PDF with one font family in the legends too. Changing the legend font size lays the legend out again, so it never covers the plot. If a named font is not installed on the machine, the legend keeps its original font and the render reports the missing font instead of failing. Colour bar tick labels are not covered yet.
