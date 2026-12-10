## Wide tables get the right axes when making a figure from data

A table with a time column followed by several measurement columns (for example `time_h, ctrl, drugA, drugB`) now defaults to time on the horizontal axis with one line per column. Before, a measurement that happened to repeat a value could be mistaken for a time-point column and pull the axes off course. Figures that would show a mean ± SD band where almost every point has only one value are no longer suggested, because such a band cannot be computed honestly.
