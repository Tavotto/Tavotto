## Excel sheets with a units row are read correctly

Many instruments export a sheet with the column names in one row and the units (min, a.u., mg/mL) in the next, sometimes with a title above both. Tavotto now recognizes that layout: the units row is no longer treated as data, all measurement columns are drawn instead of only the last one, and the units appear in the axis titles, such as "Time (min)". Columns whose units differ are no longer placed on the same axis. Sheets with a title row above the names and units, which previously could not be read at all, now work as well.
