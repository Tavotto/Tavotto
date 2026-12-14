## Transparent-background PNG export now works for figures saved with the layout

When a scripted figure had been saved in a layout and then exported as PNG or TIFF with "Transparent background" on, the figure area was still filled with opaque white. The figure and axes backgrounds are now removed as well, as long as the figure is still open in the same session. If it is not, the export falls back to the saved copy (page background only) and says so.
