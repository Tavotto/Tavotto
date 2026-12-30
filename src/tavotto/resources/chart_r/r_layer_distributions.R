# Only update the trained rows of this distribution. A separately supplied
# outlier colour lives on the geom, so it stays independent of the outline.
tavotto_distribution <- function(plot, layer, groups, key, property, value) {
  force(groups); force(key); force(property); force(value)
  if (property == "linewidth") value <- value / (ggplot2::.pt * 0.75)
  repaint <- function(old) {
    if (property != "fill" || !length(old)) return(value)
    # Preserve opacity embedded in a colour. An explicit alpha, if any, will
    # continue to override it at draw time, just as in the source plot.
    opacity <- grDevices::col2rgb(old, alpha = TRUE)[4L, ] / 255
    faded <- !is.na(old) & opacity < 1
    brush <- rep(value, length(old))
    if (any(faded)) brush[faded] <- scales::alpha(value, opacity[faded])
    brush
  }
  prepare <- function(item) {
    if (property == "visible") item <- tavotto_visibility(item)
    if (is.null(key)) return(item)
    previous <- item$geom$draw_key
    ggplot2::ggproto(NULL, item, geom = ggplot2::ggproto(NULL, item$geom,
      draw_key = function(data, params, size) {
        if (isTRUE(data$.id == key)) data[[property]] <- repaint(data[[property]])
        previous(data, params, size)
      }))
  }
  tavotto_layer(plot, layer, function(data, original, built) {
    hit <- original$group %in% groups
    stopifnot(any(hit))
    if (property == "visible") {
      if (is.null(data$.tavotto_visible)) data$.tavotto_visible <- TRUE
      data$.tavotto_visible[hit] <- value
    } else data[[property]][hit] <- repaint(data[[property]][hit])
    data
  }, prepare)
}
