geometries <- list(bar_reader)

# 图层与 ggplot_build() 的数据按原下标配对。先检查几何与位置，避免在不支持的图上求值。
layer_reader <- function(layer) {
  fixed <- layer$aes_params$fill # a gradient arrives alone or wrapped in a list
  need(!inherits(fixed, "GridPattern") && !(is.list(fixed) && any(vapply(fixed, inherits, TRUE, "GridPattern"))),
       "r_gradient_fill")
  for (reader in geometries) {
    if (inherits(layer$geom, reader$geoms)) {
      reader$check(layer)
      return(reader)
    }
  }
  refuse("r_not_bar")
}

layer_readers <- function(layers) {
  need(length(layers) == 1L, "r_layer_count")
  lapply(layers, layer_reader)
}

read_layers <- function(handlers, built, painted) {
  lapply(seq_along(handlers), function(i) {
    reader <- handlers[[i]]
    layer <- reader$read(built$data[[i]], painted$data[[i]], built$plot$scales)
    layer$reader <- reader
    layer
  })
}
