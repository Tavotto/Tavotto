# 单面板的坐标系、类别位置、刻度和轴范围。
check_panel <- function(p, handlers = NULL) {
  need(inherits(p$facet, "FacetNull"), "r_facet")
  flipped <- identical(class(p$coordinates)[1L], "CoordFlip") && length(handlers) > 0L &&
    all(vapply(handlers, function(reader) isTRUE(reader$flip), TRUE))
  need(flipped || identical(class(p$coordinates)[1L], "CoordCartesian"), "r_coordinates")
}

axis_kind <- function(scale) {
  if (scale$is_discrete()) return("category")
  name <- scale$get_transformation()$name
  if (!is.character(name) || length(name) != 1L || is.na(name)) return("other")
  if (identical(name, "identity")) return("linear")
  if (identical(name, "log-10")) return("log")
  if (identical(name, "reverse")) return("reverse")
  if (name %in% c("date", "time")) return("date")
  "other"
}

axis_scales <- function(built, handlers) {
  sx <- built$layout$panel_scales_x[[1L]]
  sy <- built$layout$panel_scales_y[[1L]]
  # CoordFlip exchanges the panel parameters but not panel_scales_x/y.
  if (inherits(built$layout$coord, "CoordFlip")) {
    swap <- sx
    sx <- sy
    sy <- swap
  }
  x <- axis_kind(sx)
  y <- axis_kind(sy)
  need(all(vapply(handlers, function(reader) x %in% reader$x, TRUE)), "r_x_not_categorical")
  need(all(vapply(handlers, function(reader) y %in% (reader$y %||% "linear"), TRUE)), "r_y_not_linear")
  need(is.null(sx$secondary.axis) || inherits(sx$secondary.axis, "waiver"), "r_secondary_axis")
  need(is.null(sy$secondary.axis) || inherits(sy$secondary.axis, "waiver"), "r_secondary_axis")
  list(x = sx, y = sy)
}

check_ticks <- function(sx, el) {
  need(is.character(sx$get_labels()), "r_formula_ticks")
  for (name in c("axis.text.x.bottom", "axis.text.y.left")) {
    e <- el(name)
    need(!blank(e), "r_hidden_ticks")
    # slanted category names are read off the drawing; value labels stay level
    need(name == "axis.text.x.bottom" || (prop(e, "angle") %||% 0) == 0, "r_rotated_ticks")
    need((prop(e, "face") %||% "plain") == "plain", "r_styled_ticks")
  }
}

# ggplot_build applies the scales before sorting lines and constructing steps.
# Undo them for both the data and ticks only after the geometry is known.
axis_values <- function(values, kind) {
  values <- as.numeric(values)
  switch(kind, log = 10^values, reverse = -values, values)
}

axis_fields <- function(params, scales, labels) {
  # grid prints missing tick labels as "NA". Change the text only: a missing
  # category can coexist with a level whose value is the string "NA".
  tick_labels <- function(values) {
    text <- as.character(values)
    text[is.na(text)] <- "NA"
    as.list(text)
  }
  axis <- function(dim) {
    scale <- scales[[dim]]
    panel <- params[[dim]]
    kind <- axis_kind(scale)
    bounds <- panel$continuous_range %||% params[[paste0(dim, ".range")]]
    fields <- list(kind = kind, title = labels[[dim]] %||% "",
                   limits = sort(axis_values(bounds, kind)))
    if (xor(kind == "reverse", grepl(dim, params$reverse %||% "none", fixed = TRUE))) fields$invert <- TRUE
    if (kind == "category") {
      values <- scale$get_limits()
      centres <- as.numeric(scale$map(values))
      breaks <- scale$get_breaks()
      positions <- as.numeric(scale$map(breaks))
      selected <- order(positions, na.last = NA)
      # Bar locators address all categories, including levels with no tick.
      if (!identical(positions[selected], centres)) fields$category_breaks <- as.list(positions[selected])
      return(c(fields, list(categories = as.list(as.character(values)),
                            major = as.list(centres), minor = list(),
                            labels = tick_labels(scale$get_labels(breaks)[selected]))))
    }
    breaks <- axis_values(panel$get_breaks(), kind)
    selected <- order(breaks, na.last = NA)
    minor <- axis_values(panel$get_breaks_minor(), kind)
    c(fields, list(major = as.list(breaks[selected]), minor = as.list(sort(minor)),
                   labels = tick_labels(panel$get_labels()[selected])))
  }
  list(x = axis("x"), y = axis("y"))
}
