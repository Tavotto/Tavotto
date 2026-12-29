# 单面板的坐标系、类别位置、刻度和轴范围。
check_panel <- function(p) {
  need(inherits(p$facet, "FacetNull"), "r_facet")
  need(identical(class(p$coordinates)[1L], "CoordCartesian"), "r_coordinates")
}

category_scale <- function(built) {
  sx <- built$layout$panel_scales_x[[1L]]
  sy <- built$layout$panel_scales_y[[1L]]
  need(sx$is_discrete(), "r_x_not_categorical")
  need(!sy$is_discrete() && identical(sy$get_transformation()$name, "identity"), "r_y_not_linear")
  need(is.null(sx$secondary.axis) || inherits(sx$secondary.axis, "waiver"), "r_secondary_axis")
  need(is.null(sy$secondary.axis) || inherits(sy$secondary.axis, "waiver"), "r_secondary_axis")
  sx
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

axis_fields <- function(params, sx, categories, positions) {
  list(
    xlim = as.numeric(params$x$continuous_range %||% params$x.range),
    ylim = as.numeric(params$y$continuous_range %||% params$y.range),
    categories = as.list(categories),
    category_labels = as.list(as.character(sx$get_labels(sx$get_breaks()))),
    positions = as.list(positions),
    y_major = as.list(as.numeric(na.omit(params$y$get_breaks()))),
    y_minor = as.list(as.numeric(na.omit(params$y$get_breaks_minor()))),
    y_labels = as.list(as.character(params$y$get_labels()[!is.na(params$y$get_breaks())]))
  )
}
