ggplot_curve_key_name <- function(kind) {
  switch(kind, GeomLine = "geom_line", GeomPath = "geom_path", GeomStep = "geom_step",
         GeomSmooth = "geom_smooth")
}

ggplot_step_parameters <- function(layer) {
  params <- layer$geom_params %||% list()
  params[intersect(c("orientation", "direction"), names(params))]
}

ggplot_step_stroke_rows <- function(line, rows, layout, panel, parameters) {
  rows$tavotto_row <- seq_len(nrow(rows))
  params <- ggplot2::GeomStep$setup_params(rows, parameters)
  params$na.rm <- TRUE
  rows <- ggplot2::GeomStep$handle_na(rows, params)
  groups <- split(rows$tavotto_row, rows$group)
  if (!length(groups) || anyNA(rows$group)) return(NULL)
  # A temporary native draw with a distinct ink for each group is used only
  # to identify its stroke. The shape and path ids must match the user's draw.
  pigments <- sprintf("#%06X", seq_along(groups))
  rows$colour <- pigments[match(as.character(rows$group), names(groups))]
  args <- list(data = rows, panel_params = layout$panel_params[[panel]], coord = layout$coord,
               flipped_aes = isTRUE(params$flipped_aes))
  if (!is.null(params$direction)) args$direction <- params$direction
  observed <- tryCatch(do.call(ggplot2::GeomStep$draw_panel, args), error = function(error) NULL)
  if (!inherits(observed, "polyline") || !identical(line$id, observed$id) ||
      !isTRUE(all.equal(as.numeric(line$x), as.numeric(observed$x), tolerance = 1e-12)) ||
      !isTRUE(all.equal(as.numeric(line$y), as.numeric(observed$y), tolerance = 1e-12))) return(NULL)
  found <- match(scales::alpha(observed$gp$col, 1), pigments)
  if (length(found) == length(unique(line$id)) && !anyNA(found) && !anyDuplicated(found)) {
    unname(groups[found])
  }
}

ggplot_curve_stroke_rows <- function(line, rows, layout, panel, steps = NULL) {
  if (!inherits(line, "polyline") || is.null(line$id)) return(NULL)
  if (!is.null(steps)) return(ggplot_step_stroke_rows(line, rows, layout, panel, steps))
  rows$tavotto_row <- seq_len(nrow(rows))
  rows <- ggplot2::GeomPath$handle_na(rows, list(na.rm = TRUE))
  rows <- rows[order(rows$group), , drop = FALSE]
  projected <- layout$coord$transform(rows, layout$panel_params[[panel]])
  runs <- split(seq_len(nrow(projected)), projected$group)
  runs <- unname(runs[lengths(runs) >= 2L])
  draw <- projected[unlist(runs, use.names = FALSE), , drop = FALSE]
  if (!identical(as.integer(line$id), rep.int(seq_along(runs), lengths(runs))) ||
      !isTRUE(all.equal(as.numeric(line$x), as.numeric(draw$x), tolerance = 1e-12)) ||
      !isTRUE(all.equal(as.numeric(line$y), as.numeric(draw$y), tolerance = 1e-12))) return(NULL)
  lapply(runs, function(indices) projected$tavotto_row[indices])
}

ggplot_curve_style_strokes <- function(line, slots, patch, authored = FALSE, local = FALSE) {
  count <- length(unique(line$id))
  base <- line$tavotto_curve_base %||% line
  current <- line$tavotto_curve_style %||% list()
  if (!is.null(patch$linewidth)) {
    width <- rep_len(line$gp$lwd, count)
    width[slots] <- patch$linewidth / ggplot_lwd_pt
    line$gp$lwd <- width
  }
  if (!is.null(patch$linestyle)) {
    style <- rep_len(line$gp$lty, count)
    if (is.numeric(style)) style <- unname(ggplot_line_types[style])
    style[slots] <- unname(ggplot_line_types[patch$linestyle])
    line$gp$lty <- style
  }
  if (!is.null(patch$color) || !is.null(patch$alpha) || !is.null(patch$visible)) {
    visible <- (current$visible %||% rep(TRUE, count))[slots]
    visible[is.na(visible)] <- TRUE
    if (!is.null(patch$visible)) visible[] <- patch$visible
    original <- rep_len(base$gp$col, count)[slots]
    original_alpha <- grDevices::col2rgb(original, alpha = TRUE)[4L, ] / 255
    opacity <- (current$alpha %||% rep(NA_real_, count))[slots]
    opacity[is.na(opacity)] <- original_alpha[is.na(opacity)]
    if (!is.null(patch$alpha)) opacity[] <- patch$alpha
    pigment <- (current$color %||% rep(NA_character_, count))[slots]
    pigment[is.na(pigment)] <- original[is.na(pigment)]
    if (!is.null(patch$color)) pigment[] <- patch$color
    line$gp$col[slots] <- scales::alpha(pigment, ifelse(visible, opacity, 0))
  }
  if (authored) {
    record <- function(style) {
      for (property in names(patch)) {
        values <- style[[property]] %||% rep(NA, count)
        values[slots] <- patch[[property]]
        style[[property]] <- values
      }
      style
    }
    shared <- line$tavotto_curve_shared
    # A local stroke does not change the style represented by the shared key.
    if (local || !is.null(shared)) {
      shared <- shared %||% current
      line$tavotto_curve_shared <- if (local) shared else record(shared)
    }
    line$tavotto_curve_base <- base
    line$tavotto_curve_style <- record(current)
  }
  line
}

ggplot_apply_curve_styles <- function(line, rows, layout, panel, values, local = FALSE, steps = NULL) {
  runs <- ggplot_curve_stroke_rows(line, rows, layout, panel, steps)
  if (is.null(runs)) stop("Tavotto could not match the R curve geometry.")
  for (slot in seq_along(runs)) {
    patch <- lapply(values, function(value) unique(value[runs[[slot]]]))
    if (any(lengths(patch) != 1L)) stop("Tavotto found a mixed R curve category.")
    patch <- Filter(function(value) !is.na(value), patch)
    if (!is.null(patch$visible)) patch$visible <- as.logical(patch$visible)
    if (length(patch)) line <- ggplot_curve_style_strokes(line, slot, patch, authored = TRUE, local = local)
  }
  line
}

ggplot_install_step_styles <- function(layer, recipes, apply, lookup) {
  steps <- ggplot_step_parameters(layer)
  ggplot_install_scoped_series_styles(layer, recipes, function(line, rows, layout, panel, values, local = FALSE) {
    apply(line, rows, layout, panel, values, local = local, steps = steps)
  }, lookup)
}

ggplot_curve_guide_style <- function(key, slots, patch) {
  if (!is.null(patch$linewidth)) key$linewidth[slots] <- patch$linewidth / ggplot_lwd_pt / ggplot2::.pt
  if (!is.null(patch$linestyle)) {
    if (is.numeric(key$linetype)) key$linetype <- unname(ggplot_line_types[key$linetype])
    key$linetype[slots] <- unname(ggplot_line_types[patch$linestyle])
  }
  if (!is.null(patch$color)) {
    opacity <- grDevices::col2rgb(key$colour[slots], alpha = TRUE)[4L, ] / 255
    key$colour[slots] <- scales::alpha(patch$color, opacity)
  }
  if (!is.null(patch$alpha)) key$alpha[slots] <- patch$alpha
  key
}

ggplot_curve_guide_recipe <- function(kind, recipes) {
  key <- ggplot_curve_key_name(kind)
  change <- function(guide, row, patch) {
    original <- guide$decor[[key]]$data
    guide$decor[[key]]$data <- ggplot_curve_guide_style(original, row, patch)
    guide
  }
  list(key = key, aesthetics = "colour", recipes = recipes, apply = change)
}
