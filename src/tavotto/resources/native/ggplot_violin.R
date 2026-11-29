ggplot_violin_groups <- function(rows) {
  split(seq_len(nrow(rows)), rows$group)
}

ggplot_violin_keys <- function(rows) {
  groups <- split(seq_len(nrow(rows)), list(rows$PANEL, rows$group), drop = TRUE)
  keys <- character(nrow(rows))
  fields <- intersect(c("group", "flipped_aes", "x", "y", "xmin", "xmax", "ymin", "ymax",
                        "violinwidth", "density", "quantile"), names(rows))
  for (indices in groups) keys[indices] <- rlang::hash(lapply(rows[indices, fields, drop = FALSE], unname))
  keys
}

ggplot_violin_layout <- function(grob, rows, layout, panel) {
  if (!inherits(grob, "gTree") || !is.null(grob$vp) || !nrow(rows) ||
      anyNA(rows$group)) return(list())
  groups <- ggplot_violin_groups(rows)
  if (length(groups) != length(grob$children)) return(list())
  lapply(seq_along(groups), function(index) {
    indices <- groups[[index]]
    series <- rows[indices, , drop = FALSE]
    violin <- grob$children[[index]]
    path <- index
    if (inherits(violin, "gTree") && is.null(violin$vp)) {
      child <- which(vapply(violin$children, inherits, logical(1L), "polygon"))
      if (length(child) != 1L) return(NULL)
      path <- c(index, child)
      violin <- violin$children[[child]]
    }
    if (!inherits(violin, "polygon") || !is.null(violin$vp)) return(NULL)
    # A second native geom draw uses the same computed positions and omits
    # its quantile strokes. It does not rebuild the plot or estimate density.
    expected <- tryCatch(ggplot2::GeomViolin$draw_group(
      series, panel_params = layout$panel_params[[panel]], coord = layout$coord,
      flipped_aes = isTRUE(series$flipped_aes[[1L]])
    ), error = function(error) NULL)
    if (!inherits(expected, "polygon") || !identical(violin$id, expected$id) ||
        !isTRUE(all.equal(as.numeric(violin$x), as.numeric(expected$x), tolerance = 1e-12)) ||
        !isTRUE(all.equal(as.numeric(violin$y), as.numeric(expected$y), tolerance = 1e-12))) return(NULL)
    list(path = path, rows = indices)
  })
}

ggplot_apply_violin_styles <- function(grob, rows, layout, panel, values) {
  members <- ggplot_violin_layout(grob, rows, layout, panel)
  edited <- Reduce(`|`, lapply(values, function(column) !is.na(column)))
  seen <- rep(FALSE, nrow(rows))
  for (member in Filter(Negate(is.null), members)) {
    indices <- member$rows
    if (!any(edited[indices])) next
    edit <- lapply(values, function(column) unique(column[indices]))
    if (any(lengths(edit) != 1L)) stop("Tavotto could not match the native R violin.")
    edit <- Filter(function(value) !is.na(value), edit)
    part <- ggplot_layer_part(grob, member$path)
    part <- ggplot_polygon_paint_style(part, edit)
    grob <- ggplot_replace_layer_part(grob, member$path, part)
    seen[indices] <- TRUE
  }
  if (any(edited & !seen)) stop("Tavotto could not match the native R violin.")
  grob
}

ggplot_violin_targets <- function(built, panels, grobs) {
  targets <- list()
  if (is.null(panels) || !ggplot_cartesian_axis_views(built$layout$coord)) return(targets)
  for (index in seq_along(grobs)) {
    if (!ggplot_stock_geom(built$plot$layers[[index]]$geom, "GeomViolin")) next
    for (draw in ggplot_panel_draws(panels, grobs[[index]], built$data[[index]])) {
      members <- ggplot_violin_layout(draw$grob, draw$rows, built$layout, draw$panel_id)
      keys <- ggplot_violin_keys(draw$rows)
      suffix <- if (panels$single) "" else paste0(".panel.", draw$panel_id)
      for (i in seq_along(members)) {
        violin <- members[[i]]
        if (is.null(violin)) next
        part <- ggplot_layer_part(draw$grob, violin$path)
        values <- Filter(Negate(is.null), ggplot_polygon_paint_values(part))
        if (!length(values)) next
        key <- keys[[violin$rows[[1L]]]]
        gid <- paste0("layer.", index, suffix, ".violin.", i, ".body")
        targets[[gid]] <- list(index = index, slot = draw$slot, child = draw$child,
          nested = violin$path, grob_name = draw$grob$name, facet = draw$facet,
          panel = draw$panel_id, clip = TRUE, context = rlang::hash(list(draw$facet, key)),
          violin_member = key, polygon_paint = TRUE, values = values,
          shape_label = paste("\u5c0f\u63d0\u7434", i))
      }
    }
  }
  targets
}
