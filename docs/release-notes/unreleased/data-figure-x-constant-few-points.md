## Data-to-figure no longer plots a constant column as the x axis, and explains very small tables first

A column whose every value is the same (a `timestep` that never changes, say) is no longer picked as the horizontal axis, because it can only draw a vertical line. This applies to the default choice, to the first column of a wide table, and to an axis you or the assistant name explicitly. If a named axis is an ID column or a constant column, it is skipped and the response now says which column and why, instead of quietly using something else. A table whose first column is constant falls back to comparison and distribution charts.

A table with fewer than 3 data rows is no longer turned into a chart straight away. The data page says how many data points there are and offers "Draw anyway". Choosing it draws the table as before; the minimum counts for fitted lines, box plots and the other charts are unchanged.
