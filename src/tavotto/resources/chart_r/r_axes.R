# 单面板的坐标系、类别位置、刻度和轴范围。
check_panel <- function(p) {
  need(inherits(p$facet, "FacetNull"), "r_facet")
  need(identical(class(p$coordinates)[1L], "CoordCartesian"), "r_coordinates")
}

axis_kind <- function(scale) {
  if (scale$is_discrete()) return("category")
  name <- scale$get_transformation()$name
  if (!is.character(name) || length(name) != 1L || is.na(name)) return("other")
  if (identical(name, "identity")) return("linear")
  if (startsWith(name, "log")) return("log")
  if (name %in% c("date", "time")) return("date")
  "other"
}

axis_scales <- function(built, handlers) {
  sx <- built$layout$panel_scales_x[[1L]]
  sy <- built$layout$panel_scales_y[[1L]]
  x <- axis_kind(sx)
  need(all(vapply(handlers, function(reader) x %in% reader$x, TRUE)), "r_x_not_categorical")
  need(axis_kind(sy) == "linear", "r_y_not_linear")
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

axis_fields <- function(params, scales, labels) {
  axis <- function(dim) {
    scale <- scales[[dim]]
    panel <- params[[dim]]
    kind <- axis_kind(scale)
    fields <- list(kind = kind, title = labels[[dim]] %||% "",
                   limits = as.numeric(panel$continuous_range %||% params[[paste0(dim, ".range")]]))
    if (kind == "category") {
      values <- scale$get_limits()
      return(c(fields, list(categories = as.list(as.character(values)),
                            major = as.list(as.numeric(scale$map(values))), minor = list(),
                            labels = as.list(as.character(scale$get_labels(scale$get_breaks()))))))
    }
    breaks <- panel$get_breaks()
    c(fields, list(major = as.list(as.numeric(na.omit(breaks))),
                   minor = as.list(as.numeric(na.omit(panel$get_breaks_minor()))),
                   labels = as.list(as.character(panel$get_labels()[!is.na(breaks)]))))
  }
  list(x = axis("x"), y = axis("y"))
}
