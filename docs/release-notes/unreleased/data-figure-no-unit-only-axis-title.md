## Data-to-figure no longer titles an axis with a bare unit

When several columns share one value axis and have a common unit but no common quantity name, the generated figure used to title the axis with just the unit, such as "(a.u.)" (or "(%)" for composition charts). The axis title is now left empty in that case: each line is already named in the legend, which keeps the unit. When the columns do share a quantity name, the title still reads "quantity (unit)". A numeric axis without a title is flagged by the "Axis without a title" check so you can add one.
