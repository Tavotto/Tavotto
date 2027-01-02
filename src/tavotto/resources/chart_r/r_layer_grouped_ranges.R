# 按原来的组号定位，改成相同笔色后仍然分得清。示意只改该层在该项上的一笔。
tavotto_range_group <- function(plot, layer, groups, key, field, value) {
  force(groups); force(key); force(field); force(value)
  apply_style <- function(data, hit, fatten) {
    if (field == "size") {
      pen <- data$stroke[hit] * ggplot2::.stroke / 2
      data$size[hit] <- (value / .75 - pen) / ggplot2::.pt / fatten
    } else if (field == "fill") {
      opacity <- grDevices::col2rgb(data$fill[hit], alpha = TRUE)[4L, ] / 255
      data$fill[hit] <- scales::alpha(value, opacity)
    } else {
      if (field == "linetype" && is.numeric(data$linetype))
        data$linetype <- c("blank", "solid", "44", "13", "1343", "73", "2262")[data$linetype + 1L]
      data[[field]][hit] <- value
    }
    data
  }
  prepare <- function(item) {
    if (is.null(key)) return(item)
    previous <- item$geom$draw_key
    ggplot2::ggproto(NULL, item, geom = ggplot2::ggproto(NULL, item$geom,
      draw_key = function(data, params, size) {
        if (isTRUE(data$.id == key)) data <- apply_style(data, TRUE, params$fatten)
        previous(data, params, size)
      }))
  }
  paint <- function(data, original, built) {
    hit <- original$group %in% groups
    stopifnot(any(hit))
    apply_style(data, hit, built$plot$layers[[layer]]$computed_geom_params$fatten)
  }
  tavotto_layer(plot, layer, paint, prepare)
}
