# 只改这一层自己的柱与图例样本。不能改整张图共用的填充比例尺。
tavotto_layer_bar <- function(plot, layer, category, group, fill = NULL, colour = NULL, linewidth = NULL, row = NULL) {
  force(category); force(group); force(fill); force(colour); force(linewidth); force(row)
  whole <- is.null(category) && is.null(row)
  key_fill <- NULL
  prepare <- function(item) {
    if (!whole || is.null(group)) return(item)
    key <- item$geom$draw_key
    ggplot2::ggproto(NULL, item, geom = ggplot2::ggproto(NULL, item$geom,
      draw_key = function(data, params, size) {
        grob <- key(data, params, size)
        if (identical(data$fill, key_fill)) {
          if (!is.null(fill)) grob$gp$fill <- scales::alpha(fill, data$alpha)
          if (!is.null(colour)) grob$gp$col <- colour
          if (!is.null(linewidth)) grob$gp$lwd <- linewidth * ggplot2::.pt
        }
        grob
      }))
  }
  paint <- function(data, original, built) {
    hit <- rep(TRUE, nrow(original))
    level <- 1L
    if (!is.null(group)) {
      scale <- built$plot$scales$get_scales("fill")
      levels <- scale$get_limits()
      level <- match(group, as.character(levels))
      fills <- scale$map(levels)
      # 副本重画时数据或色标可能已经改变。包括 NA 在内，命中的填色必须只属于一组。
      if (is.na(level) || sum(fills %in% fills[level]) != 1L)
        stop("Tavotto：要改的柱认不准，请删掉这次修改", call. = FALSE)
      key_fill <<- fills[level]
      hit <- original$fill %in% key_fill
    }
    if (!is.null(category)) {
      x <- if (any(original$flipped_aes)) built$layout$panel_scales_y[[1L]] else built$layout$panel_scales_x[[1L]]
      d <- ggplot2::flip_data(original)
      where <- match(round((d$xmin + d$xmax) / 2), as.numeric(x$map(x$get_limits())))
      hit <- hit & !is.na(where) & as.character(x$get_limits())[where] == category
    }
    if (!is.null(row)) hit <- hit & seq_len(nrow(original)) == row
    if (anyNA(hit) || !any(hit) || (!whole && sum(hit) != 1L))
      stop("Tavotto：要改的柱认不准，请删掉这次修改", call. = FALSE)
    if (!is.null(fill)) {
      data$fill[hit] <- fill
      if (whole)
        attr(data, "tavotto_fills") <- rbind(attr(data, "tavotto_fills"), data.frame(level, fill))
    }
    if (!is.null(colour)) {
      data$colour[hit] <- colour
      if (whole && is.null(group)) attr(data, "tavotto_edge") <- colour
    }
    if (!is.null(linewidth)) data$linewidth[hit] <- linewidth
    data
  }
  tavotto_layer(plot, layer, paint, prepare)
}
