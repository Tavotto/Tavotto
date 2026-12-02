# The desktop renderer and exported source use the same sampled colour mapping.
ggplot_palette <- function(packed) {
  starts <- seq.int(1L, nchar(packed), by = 6L)
  colors <- paste0("#", substring(packed, starts, starts + 5L))
  size <- length(colors)
  function(x) {
    index <- pmax(1, pmin(floor(x * size) + 1, size))
    index[!is.finite(x)] <- NA_integer_
    colors[index]
  }
}

ggplot_set_colour_mapping <- function(scale, limits, packed, bin_breaks = NULL) {
  binned <- inherits(scale, "ScaleBinned")
  if (!is.null(limits)) {
    scale$limits <- scale$get_transformation()$transform(limits)
    if (binned) {
      scale$tavotto_colour_breaks <- bin_breaks
      in_range <- bin_breaks[bin_breaks >= limits[[1L]] & bin_breaks <= limits[[2L]]]
      # Keep all surviving cuts in data units. A range inside one bin
      # still needs its endpoints to draw a single native colour band.
      has_cut <- any(in_range > limits[[1L]] & in_range < limits[[2L]])
      scale$breaks <- if (has_cut) in_range else limits
    } else {
      scale$breaks <- ggplot2::waiver()
    }
    # Extrema use endpoint colors, while missing values keep the source color.
    scale$oob <- scales::squish
  }
  if (!is.null(packed)) scale$palette <- ggplot_palette(packed)
  if (binned) scale$palette.cache <- NULL
  scale
}
