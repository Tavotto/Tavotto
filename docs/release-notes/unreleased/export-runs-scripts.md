## Exporting SVG or EPS runs the figure's script when needed

If a figure has to be redrawn by its script before it can be exported as SVG or EPS, Tavotto now runs the script during export instead of asking you to run it first. If the script fails, that figure's SVG or EPS is skipped with a message, and the other formats are exported as usual.
