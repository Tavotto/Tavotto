## The assistant passes the columns you named when it draws from data

When you ask the assistant for a figure and name the columns, for example "plot ctrl, drugA and drugB against time_h", it now passes the X axis, the plotted columns and the grouping column to Tavotto directly instead of in a sentence. Tavotto checks them with the same rules as the data panel, so the options match what you asked for more often. If a column cannot be used, Tavotto ignores it and picks the columns as before.
