## Data to Figure is now on by default

"From data to figure" is available as soon as you open a project: pick a data file and Tavotto offers a few ways to draw it. It was an off-by-default experiment before. To turn it off, set `ai.data_figure.enabled` to `false` in the AI settings; the old chat-panel form and the candidate copies used by the figure assistant stay behind their own switch and remain off.

Your data stays on your computer unless you have connected an AI and use "read the data": then the table names, column names, each column's type and summary statistics, and up to 20 text samples per column are sent to the AI you connected, but not the data rows themselves. "Let the AI prepare the data" (the AI writes and test-runs a script) is a separate switch, `ai.data_figure.prepare`, and stays off until you turn it on.
