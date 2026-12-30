# Only update the trained rows of this distribution. A separately supplied
# outlier colour lives on the geom, so it stays independent of the outline.
tavotto_distribution <- function(plot, layer, groups, key, property, value) {
  force(groups); force(key); force(property); force(value)
  if (property == "linewidth") value <- value / (ggplot2::.pt * 0.75)
  prepare <- function(item) {
    if (is.null(key)) return(item)
    previous <- item$geom$draw_key
    ggplot2::ggproto(NULL, item, geom = ggplot2::ggproto(NULL, item$geom,
      draw_key = function(data, params, size) {
        if (isTRUE(data$.id == key)) data[[property]] <- value
        previous(data, params, size)
      }))
  }
  tavotto_layer(plot, layer, function(data, original, built) {
    hit <- original$group %in% groups
    stopifnot(any(hit))
    data[[property]][hit] <- value
    data
  }, prepare)
}
