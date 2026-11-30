## Fonts set inside `plt.rc_context` now match running the script directly

If a script sets `font.serif` (or `font.sans-serif` / `font.monospace`) inside a `with plt.rc_context({...}):` block and saves the figure there, the preview and the export used to fall back to DejaVu for Latin text and tick labels, and Chinese text came out in Tavotto's fallback font instead of the one the script named. They now use the font the script chose at the moment it saved, the same as running the script in a terminal. Scripts that don't use `rc_context` are unchanged.
