## Respect unit rows when suggesting an equality line

When CSV or Excel lists column units in a separate row, the scatter recommendation no longer adds a `y = x` reference line for axes with different units, such as nm and µm. Matching units can still get an equality line. The source data and its units are not changed.
