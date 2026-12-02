## Figure relation hints no longer come from another variant's render

While a panel's own render is still being drawn, Tavotto may keep showing the last finished render of the same file. The relation checks in the pre-export review (error-bar colour, condition styles) now ignore that borrowed render, so a panel is only flagged for what it actually shows.
