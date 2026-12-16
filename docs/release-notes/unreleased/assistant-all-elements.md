## Assistant: "change all fonts" now reaches every subplot

On a figure with several subplots, an instruction such as "set all fonts to 7 pt" could change only the first subplot, or nothing at all, because the assistant was shown just part of the figure's elements. The assistant now applies "all" and "every" instructions across the whole figure, and spreads the elements it is shown evenly over all subplots.
