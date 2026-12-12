## Applying a palette no longer recolors the inner parts of violin and box plots

When a canvas palette was applied, the median lines, whiskers and inner box of violin and box plots were treated as data series and recolored, while the violin bodies kept their original colors. These parts are now recognized as decorations and left unchanged. When a figure's data series cannot be identified at all, the palette is not applied to it and the palette panel says so.
