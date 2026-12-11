## Figures you add no longer land on top of each other

When you add a figure and it does not fit in the free space of the canvas, Tavotto shrinks the new figure (keeping its proportions) into the best free area, and the status bar says how much it was scaled. Dropping a figure at a point keeps that point and shrinks only the new figure if it would cover something.

Your existing figures are moved only when there is no useful free area left for the new one. In that case Tavotto re-arranges the figures on the canvas into a simple grid that fits the page, in the same single undo step as the add. Figures that are locked, grouped, cropped or placed inside another figure are never moved, and a canvas with annotations on it is never re-arranged; in those cases the new figure is shrunk into whatever space remains. Page size, fonts and scripts are never changed.
