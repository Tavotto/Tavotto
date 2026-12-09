## Check catches canvas text sitting on top of text inside a figure

The problem check now warns when a text box on the canvas, such as a panel label like (a), overlaps text drawn inside a figure: tick labels, axis titles, legend text, titles or annotations. It compares the box on the canvas with the exact position of each piece of text in the figure. If the figure's exact layout isn't known yet, for example because it hasn't been drawn or has been rotated or flipped, the check says it can't be verified instead of passing silently.
