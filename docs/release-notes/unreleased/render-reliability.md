## More reliable previews when editing figures quickly

Repeated edits to the same panel now replace queued previews. Closing a panel discards its pending work, and a damaged SVG leaves the last valid picture on screen. For a single-line plot title whose position is fixed, changing the font size gives immediate visual feedback while the final render is prepared.

A temporary failure to start a Python worker can be retried once. Built-in data charts can also recover from a confirmed worker exit. Cancelling a render does not trigger this recovery, and it never replays a user script after execution starts.
