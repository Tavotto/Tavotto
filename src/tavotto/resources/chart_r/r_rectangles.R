# ggplot_build keeps the infinite ends of an annotation. Only those ends
# follow the viewport; finite coordinates still belong to their own axis.
rectangle_reader <- function(reader, data) {
  bounds <- data[c("xmin", "xmax", "ymin", "ymax")]
  if (!any(vapply(bounds, function(v) any(is.infinite(v)), TRUE))) return(reader)
  reader$name <- "panel_spans"
  reader$x <- reader$y <- c("linear", "reverse", "log", "category", "date")
  reader$read <- function(data, painted, scale, layer) {
    need(is.null(scale("fill")) && is.null(scale("colour")), "r_legend_unrecognised")
    need(all(complete.cases(data[names(bounds)])), "r_missing_values")
    # Equal infinite ends can leave a whole axis untrained. Report the
    # empty span before measuring any missing axis cells in the layout.
    collapsed <- function(lo, hi) any(is.infinite(lo) & lo == hi)
    need(!collapsed(data$xmin, data$xmax) && !collapsed(data$ymin, data$ymax), "r_unbounded_rect")
    need(all(painted$linetype %in% c(1, "solid")), "r_line_style")
    need(is.null(layer$computed_geom_params$linejoin) ||
         layer$computed_geom_params$linejoin == "mitre", "r_line_style")
    list(data = painted, original = data$alpha, guide = list(aesthetic = "fill", levels = character()))
  }
  reader$locate <- function(layer, axes) {
    for (d in c("x", "y")) {
      fields <- paste0(d, c("min", "max"))
      for (key in fields) {
        values <- layer$data[[key]]
        finite <- is.finite(values)
        if (axes[[d]]$kind == "reverse") values <- -values else
          values[finite] <- axis_values(values[finite], axes[[d]]$kind)
        need(all(is.finite(values[finite])), "r_nonfinite_coordinate", axis = d)
        layer$data[[key]] <- values
      }
    }
    layer
  }
  reader$fields <- span_fields
  reader$scale <- function(guide) list()
  reader
}

span_fields <- function(layer) {
  data <- layer$data
  brush <- trace_ink(ifelse(is.na(data$fill), "white", data$fill), data$alpha)
  edge <- trace_ink(data$colour, rep(NA_real_, nrow(data)))
  need(all(is.na(data$colour) | edge$alpha == 1 | edge$alpha == brush$alpha), "r_line_style")
  lapply(seq_len(nrow(data)), function(i) {
    if (!is.na(data$fill[i]) && is.na(data$colour[i]))
      brush$alpha[i] <- brush_opacity(brush$alpha[i], data$alpha[i], layer$original[i])
    xs <- sort(c(data$xmin[i], data$xmax[i]))
    ys <- sort(c(data$ymin[i], data$ymax[i]))
    need(xs[1L] < xs[2L] && ys[1L] < ys[2L], "r_unbounded_rect")
    list(x = as.list(xs[is.finite(xs)]), y = as.list(ys[is.finite(ys)]),
         edges = as.list(c("xmin", "xmax", "ymin", "ymax")[is.infinite(c(xs, ys))]),
         fill = if (is.na(data$fill[i])) "none" else brush$rgb[i],
         opacity = brush$alpha[i], opaque_edge = !is.na(data$colour[i]) && edge$alpha[i] == 1,
         edge = if (is.na(data$colour[i])) "none" else edge$rgb[i],
         width = if (is.na(data$colour[i])) 0 else stroke(data$linewidth[i]))
  })
}
