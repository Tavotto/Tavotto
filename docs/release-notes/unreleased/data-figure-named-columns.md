## Naming several columns in one sentence now draws all of them

When you ask for a figure in words and name several columns — "plot ctrl, drugA and drugB against time_h", or the same request in Chinese — Tavotto now draws one line per named column and puts the column after "against", "versus", "over" or "as a function of" on the horizontal axis. Previously it drew only the first named column and used the second one as the horizontal axis. Columns in different units still cannot share one axis; in that case the first named column is drawn and the rest can be plotted separately.
