# Tavotto：柱子改色、改描边。整段连同下面的调用删掉，图就回到原样。
# 按类别文字和图例取值认柱，命中不是恰好 1 根就报错；类别给 NULL 是整组，图例色块一起改。
tavotto_bar <- function(plot, category, group, fill = NULL, colour = NULL, linewidth = NULL) {
  force(category); force(group); force(fill); force(colour); force(linewidth)
  earlier <- attr(plot, "tavotto_bar")
  attr(plot, "tavotto_bar") <- c(earlier, list(list(
    category = category, group = group, fill = fill, colour = colour, linewidth = linewidth)))
  if (inherits(plot, "tavotto_bar")) return(plot)
  registerS3method("ggplot_build", "tavotto_bar", function(plot, ...) {
    inner <- plot
    class(inner) <- setdiff(class(inner), "tavotto_bar")
    whole <- Filter(function(e) is.null(e$category) && !is.null(e$group), attr(plot, "tavotto_bar"))
    painted <- new.env()
    if (length(whole)) {
      layer <- inner$layers[[1L]]
      key <- layer$geom$draw_key
      inner$layers[[1L]] <- ggplot2::ggproto(NULL, layer, geom = ggplot2::ggproto(NULL, layer$geom,
        draw_key = function(data, params, size) {
          # 只换描边的画法、不换进数据：色块大小保持原图的
          grob <- key(data, params, size)
          for (edit in whole) if (identical(data$fill, painted[[edit$group]])) {
            if (!is.null(edit$colour)) grob$gp$col <- edit$colour
            if (!is.null(edit$linewidth)) grob$gp$lwd <- edit$linewidth * ggplot2::.pt
          }
          grob
        }))
    }
    built <- ggplot2::ggplot_build(inner)
    data <- built$data[[1L]]
    x <- built$layout$panel_scales_x[[1L]]
    where <- match(round((data$xmin + data$xmax) / 2), as.numeric(x$map(x$get_limits())))
    scale <- built$plot$scales$get_scales("fill")
    # 原图的分组按改色前的颜色认
    key_of <- if (is.null(scale)) rep(NA_character_, nrow(data)) else
      as.character(scale$get_limits())[match(data$fill, scale$map(scale$get_limits()))]
    for (edit in whole) assign(edit$group,
      scale$map(scale$get_limits())[match(edit$group, as.character(scale$get_limits()))], painted)
    for (edit in attr(plot, "tavotto_bar")) {
      hit <- which((if (is.null(edit$category)) TRUE else
                      as.character(x$get_limits())[where] == edit$category) &
                     (if (is.null(edit$group)) rep(TRUE, nrow(data)) else key_of == edit$group))
      if (!length(hit) || (!is.null(edit$category) && length(hit) != 1L))
        stop("Tavotto：要改的柱认不准（命中 ", length(hit), " 根），请删掉这次修改", call. = FALSE)
      if (!is.null(edit$fill)) built$data[[1L]]$fill[hit] <- edit$fill
      if (!is.null(edit$colour)) built$data[[1L]]$colour[hit] <- edit$colour
      if (!is.null(edit$linewidth)) built$data[[1L]]$linewidth[hit] <- edit$linewidth
    }
    built
  }, envir = asNamespace("ggplot2"))
  class(plot) <- c("tavotto_bar", class(plot))
  plot
}

# 整组改填充色：只换这一组在填充色标里的颜色，图例色块跟着变；名称、顺序、标签不动。
tavotto_group <- function(plot, group, fill) {
  force(group); force(fill)
  scale <- ggplot2::ggplot_build(plot)$plot$scales$get_scales("fill")
  if (is.null(scale) || sum(as.character(scale$get_limits()) == group) != 1L)
    stop("Tavotto：要改色的组认不准，请删掉这次修改", call. = FALSE)
  recoloured <- ggplot2::ggproto(NULL, scale, map = function(self, x, limits = self$get_limits()) {
    out <- ggplot2::ggproto_parent(scale, self)$map(x, limits)
    out[as.character(x) %in% group] <- fill
    out
  })
  suppressMessages(plot + recoloured)
}
