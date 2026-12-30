# Replay the captured positions before training the final scales. Preserve
# both unadjusted columns for data checks when the copy is opened again.
tavotto_positions <- function(plot, layer, x, y) {
  force(x); force(y)
  position <- ggplot2::ggproto(NULL, ggplot2::position_identity(),
    compute_layer = function(data, params, layout) {
      stopifnot(nrow(data) == length(x), nrow(data) == length(y))
      data$.observed_x <- as.numeric(data$x)
      data$.observed_y <- as.numeric(data$y)
      data$x[] <- x
      data$y[] <- y
      data
    })
  original <- plot$layers[[layer]]
  plot$layers[[layer]] <- ggplot2::ggproto(NULL, original, position = position)
  plot
}
