## Figures added to a canvas now fit inside the page, and the grid arrangement respects the page size

Adding a figure that is larger than the page used to scale it only partly, so it could stick out of the page, and adding several such figures stacked them all at the same spot. New figures are now scaled down to fit inside the page and no longer land on top of each other. Arranging a selection as a grid now picks the number of columns that fits the page width and, if the grid still does not fit, shrinks the figures evenly so the whole grid stays on the page.

Also fixed: when the selection is a whole group, the inspector title now names the group instead of only "N objects selected"; a new canvas takes the lowest free "Figure N" name instead of skipping numbers; and a brace dragged horizontally is now drawn sideways across the dragged length instead of as a 1 mm sliver.
