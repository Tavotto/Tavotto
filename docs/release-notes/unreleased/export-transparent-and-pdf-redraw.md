## Transparent PNG / TIFF now drop the figure's own background, and PDF originals with font problems are redrawn before export

With **Transparent background** ticked, a figure that has a script is redrawn with a transparent figure and axes background for PNG and TIFF, instead of only removing the canvas behind it; PDF, SVG and EPS from the same export are unchanged. Figures without a script still lose only the canvas background, and the export dialog says so. If a script can no longer run, the export still finishes with the canvas background removed and a note naming the figure.

When a script-backed figure's PDF original uses Type 3 fonts or is missing glyphs, the export now redraws it from the script by default (after a trial run, and you can keep using the original file instead). The style-check report records `figure_transparent` when a figure's own background was removed.
