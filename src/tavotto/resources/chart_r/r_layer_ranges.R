# 只改该层的绘制参数。外框和横杠共用原始颜色时也能分别修改。
tavotto_range <- function(plot, layer, part, field, value) {
  force(part); force(field); force(value)
  prepare <- function(item) {
    if (part %in% c("data", "face")) return(item)
    params <- item$geom_params
    params[[part]][[field]] <- value
    ggplot2::ggproto(NULL, item, geom_params = params)
  }
  paint <- function(data, original, built) {
    if (part == "face") {
      opacity <- grDevices::col2rgb(data$fill, alpha = TRUE)[4L, ] / 255
      data$fill <- value
      faded <- opacity < 1
      if (any(faded)) data$fill[faded] <- scales::alpha(value, opacity[faded])
    } else if (field == "size") {
      fatten <- built$plot$layers[[layer]]$computed_geom_params$fatten
      pen <- data$stroke * ggplot2::.stroke / 2
      data$size <- (value / .75 - pen) / ggplot2::.pt / fatten
    } else if (part == "data") data[[field]] <- value
    data
  }
  tavotto_layer(plot, layer, paint, prepare)
}
