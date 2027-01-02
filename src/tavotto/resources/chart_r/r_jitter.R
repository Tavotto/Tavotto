# Observe just the chosen print. The original position object draws once
# in its own place in the script's RNG stream. Never rebuild to get a seed.
jitter_recorder <- function() {
  base <- asNamespace("base")
  draw <- utils::getS3method("print", "ggplot2::ggplot", envir = base)
  pending <- FALSE
  recorded <- list()
  wrap <- function(item, index) {
    force(index)
    original <- item$position
    position <- ggplot2::ggproto(NULL, original,
      compute_layer = function(data, params, layout) {
        moved <- original$compute_layer(data, params, layout)
        recorded[[index]] <<- moved[c("x", "y")]
        moved
      })
    ggplot2::ggproto(NULL, item, position = position)
  }
  observe <- function(x, ...) {
    if (pending) {
      pending <<- FALSE
      for (i in seq_along(x$layers)) {
        layer <- x$layers[[i]]
        if (inherits(layer$geom, "GeomPoint") &&
            inherits(layer$position, c("PositionJitter", "PositionJitterdodge")))
          x$layers[[i]] <- wrap(layer, i)
      }
    }
    draw(x, ...)
  }
  install <- function(f) registerS3method("print", "ggplot2::ggplot", f, envir = base)
  install(observe)
  list(
    arm = function() pending <<- TRUE,
    close = function() install(draw),
    freeze = function(plot) {
      for (i in seq_along(recorded)) {
        data <- recorded[[i]]
        if (!is.null(data)) plot <- tavotto_positions(plot, i, data$x, data$y, advance = FALSE)
      }
      plot
    }
  )
}
