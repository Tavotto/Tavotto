## A text x axis is no longer dropped when every numeric column is plotted

When the suggested chart used a text column (names) as the x axis and listed all of the table's numeric columns as y, Tavotto could silently ignore the x axis and offer a distribution of each numeric column on its own. It now keeps the names as the x axis, or says it cannot draw the figure when there are too many names to fit, instead of showing a different chart than the one asked for.
