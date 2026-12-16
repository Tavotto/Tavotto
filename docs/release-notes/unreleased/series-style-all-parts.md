## Changing a series' colour or line style no longer leaves part of it behind

When the assistant is asked to restyle a curve (for example "make the treated curve a grey dashed line") and the change would not reach every part of that series inside the figure, such as its point layer or a legend entry drawn by the script itself, the request is now handed to a script edit instead of changing only the line. The Problems panel also flags a script-drawn legend entry whose colour or line style differs from the curve it names.
