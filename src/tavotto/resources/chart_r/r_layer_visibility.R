# Filter at the last drawing step. The built layer keeps its row numbers,
# positions, scales and original ink, including when every row is hidden.
tavotto_visibility <- function(item) {
  parent <- item$geom
  if (isTRUE(parent$tavotto_visibility)) return(item)
  geom <- ggplot2::ggproto(NULL, parent, tavotto_visibility = TRUE,
    draw_layer = function(self, data, params, layout, coord) {
      if (!is.null(data$.tavotto_visible))
        data <- data[data$.tavotto_visible, , drop = FALSE]
      ggplot2::ggproto_parent(parent, self)$draw_layer(data, params, layout, coord)
    })
  ggplot2::ggproto(NULL, item, geom = geom)
}
