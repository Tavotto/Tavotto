# 只改这一层自己的柱与图例样本。不能改整张图共用的填充比例尺。
tavotto_layer_bar <- function(plot, layer, category, group, fill = NULL, colour = NULL, linewidth = NULL) {
  force(category); force(group); force(fill); force(colour); force(linewidth)
  key_fill <- NULL
  prepare <- function(item) {
    if (!is.null(category) || is.null(group)) return(item)
    key <- item$geom$draw_key
    ggplot2::ggproto(NULL, item, geom = ggplot2::ggproto(NULL, item$geom,
      draw_key = function(data, params, size) {
        grob <- key(data, params, size)
        if (identical(data$fill, key_fill)) {
          if (!is.null(fill)) grob$gp$fill <- fill
          if (!is.null(colour)) grob$gp$col <- colour
          if (!is.null(linewidth)) grob$gp$lwd <- linewidth * ggplot2::.pt
        }
        grob
      }))
  }
  paint <- function(data, original, built) {
    hit <- rep(TRUE, nrow(original))
    if (!is.null(group)) {
      scale <- built$plot$scales$get_scales("fill")
      levels <- scale$get_limits()
      level <- match(group, as.character(levels))
      key_fill <<- scale$map(levels)[level]
      hit <- original$fill == key_fill
    }
    if (!is.null(category)) {
      x <- built$layout$panel_scales_x[[1L]]
      where <- match(round((original$xmin + original$xmax) / 2), as.numeric(x$map(x$get_limits())))
      hit <- hit & as.character(x$get_limits())[where] == category
    }
    if (anyNA(hit) || !any(hit) || (!is.null(category) && sum(hit) != 1L))
      stop("Tavotto：要改的柱认不准，请删掉这次修改", call. = FALSE)
    if (!is.null(fill)) {
      data$fill[hit] <- fill
      if (is.null(category) && !is.null(group))
        attr(data, "tavotto_fills") <- rbind(attr(data, "tavotto_fills"), data.frame(level, fill))
    }
    if (!is.null(colour)) data$colour[hit] <- colour
    if (!is.null(linewidth)) data$linewidth[hit] <- linewidth
    data
  }
  tavotto_layer(plot, layer, paint, prepare)
}
