ggplot_polygon_paint_values <- function(body) {
  if (!is.null(body$tavotto_polygon_paint)) return(body$tavotto_polygon_paint)
  fill <- ggplot_uniform_pigment(body$gp$fill)
  edge <- ggplot_uniform_pigment(body$gp$col)
  width <- unique(body$gp$lwd) * ggplot_lwd_pt
  if (is.null(fill) || is.null(edge) || length(width) != 1L || !is.finite(width)) return(NULL)
  list(facecolor = fill$rgb, edgecolor = edge$rgb, linewidth = width,
       alpha = if (fill$alpha == edge$alpha) fill$alpha)
}

ggplot_polygon_paint_update <- function(original, edits) {
  for (prop in names(edits)) {
    value <- edits[[prop]]
    valid <- prop %in% names(Filter(Negate(is.null), original)) && switch(prop,
      facecolor = , edgecolor = is.character(value) && length(value) == 1L &&
        !is.na(value) && (value == "none" || grepl("^#[0-9A-Fa-f]{6}$", value)),
      linewidth = is.numeric(value) && length(value) == 1L && is.finite(value) && value >= 0 && value <= 5,
      alpha = is.numeric(value) && length(value) == 1L && is.finite(value) && value >= 0 && value <= 1,
      FALSE)
    if (!valid) stop("Invalid native R polygon style.")
  }
  utils::modifyList(original, edits %||% list())
}

ggplot_polygon_paint_style <- function(body, edits) {
  current <- ggplot_polygon_paint_update(ggplot_polygon_paint_values(body), edits)
  for (pair in list(c("facecolor", "fill"), c("edgecolor", "col"))) {
    if (!is.null(edits[[pair[[1L]]]]) || !is.null(edits$alpha)) {
      channel <- pair[[2L]]
      body$gp[[channel]] <- ggplot_edit_pigment(current[[pair[[1L]]]],
        ggplot_uniform_pigment(body$gp[[channel]]), edits$alpha, current$alpha)
    }
  }
  if (!is.null(edits$linewidth)) body$gp$lwd <- current$linewidth / ggplot_lwd_pt
  body$tavotto_polygon_paint <- current
  body
}
