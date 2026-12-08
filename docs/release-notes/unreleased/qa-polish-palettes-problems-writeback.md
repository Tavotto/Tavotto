## Smaller fixes from the 1.0 pre-release test

- The palette menu no longer hides scheme names behind a long source name; the source is shortened instead, and the full name appears on hover.
- Recommended palettes no longer put a near-monochrome scheme (such as turku S for three groups) at the top; such schemes are listed after the clearly distinguishable ones.
- In data-to-figure charts with lines and markers, the legend now shows a line with a marker instead of a colour block. When several Y columns share no common name or unit, the Y-axis title is left empty instead of listing the column names, since the legend already names each series.
- In the problems panel, page-level issues from different canvases now carry the canvas name instead of all being called "The whole canvas".
- When a figure's source file is no longer in the project, its canvas badge says "Source file missing" instead of "Approximate preview".
- The write-back dialog lists only the files that will actually be overwritten and names the real folder. Backups made before writing back are now kept in the project's own `tavottofile/original_backups` folder rather than in the app cache; backups already in the old location are left where they are.
- `tavotto --help` lists all user-facing commands and explains `--port` and `--no-browser`; the install guides and READMEs now use the current names of the Settings sections.
