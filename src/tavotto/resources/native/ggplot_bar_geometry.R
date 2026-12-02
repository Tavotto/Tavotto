# Draw-time bar geometry is shared by the editor and generated R source.
# Stat and position calculations have already produced the rows and centres.
ggplot_project_bar_ends <- function(span, panel, coord, lower, upper) {
  ends <- stats::setNames(data.frame(lower, upper), span$ends)
  projected <- coord$transform(ends, panel)
  list(origin = as.numeric(projected[[span$origin_key]]),
       dimension = as.numeric(projected[[span$ends[[2L]]]] - projected[[span$ends[[1L]]]]))
}

ggplot_bar_width_dimensions <- function(span, width, panel, coord) {
  if (any(!is.finite(width) | width <= 0)) {
    stop("The native R bar width cannot be represented at the captured positions.")
  }
  lower <- span$centre - width / 2
  upper <- span$centre + width / 2
  if (!isTRUE(panel[[span$axis]]$scale_is_discrete)) {
    transform <- panel[[span$axis]]$scale$get_transformation()
    if (identical(transform$name, "log-10") && any(lower <= 0)) {
      stop("The native R bar width would cross zero on a logarithmic axis.")
    }
    lower <- transform$transform(lower)
    upper <- transform$transform(upper)
  }
  if (any(!is.finite(lower) | !is.finite(upper) | upper <= lower)) {
    stop("The native R bar width cannot be represented at the captured positions.")
  }
  dims <- ggplot_project_bar_ends(span, panel, coord, lower, upper)
  if (any(!is.finite(dims$origin) | !is.finite(dims$dimension) | dims$dimension == 0)) {
    stop("The native R bar width cannot be represented in the current view.")
  }
  dims
}

ggplot_bar_span <- function(layout, panel_id, data, rect, transforms = NULL) {
  flipped <- unique(data$flipped_aes)
  if (length(flipped) != 1L || is.na(flipped) ||
      !identical(as.list(layout$coord)$transform, as.list(ggplot2::CoordCartesian)$transform)) {
    return(NULL)
  }
  axis <- if (flipped) "y" else "x"
  ends <- paste0(axis, c("min", "max"))
  if (!all(ends %in% names(data))) return(NULL)
  panel <- layout$panel_params[[panel_id]]
  coord <- layout$coord
  lower <- as.numeric(data[[ends[[1L]]]])
  upper <- as.numeric(data[[ends[[2L]]]])
  span <- list(axis = axis, ends = ends, origin_key = ends[[if (flipped) 2L else 1L]],
               dimension = if (flipped) "height" else "width",
               panel = panel, coord = coord,
               prop = if (flipped) "bar_thickness" else "bar_width")
  original <- ggplot_project_bar_ends(span, panel, coord, lower, upper)
  if (!isTRUE(panel[[axis]]$scale_is_discrete)) {
    transform <- panel[[axis]]$scale$get_transformation()
    if (!is.null(transforms) && !transform$name %in% transforms) return(NULL)
    lower <- transform$inverse(lower)
    upper <- transform$inverse(upper)
  }
  width <- upper - lower
  centre <- lower + width / 2
  if (any(!is.finite(width) | width <= 0 | !is.finite(centre))) return(NULL)
  span$centre <- centre
  authored <- attr(rect, "tavotto_bar_width", exact = TRUE)
  if (!is.null(authored)) {
    if (!is.numeric(authored) || !length(authored) %in% c(1L, length(centre)) ||
        any(!is.na(authored) & (!is.finite(authored) | authored <= 0))) return(NULL)
    authored <- rep_len(authored, length(centre))
    width[!is.na(authored)] <- authored[!is.na(authored)]
    original <- ggplot_bar_width_dimensions(span, width, panel, coord)
  }
  if (!isTRUE(all.equal(original$origin, as.numeric(rect[[axis]]), tolerance = 1e-12)) ||
      !isTRUE(all.equal(original$dimension, as.numeric(rect[[span$dimension]]), tolerance = 1e-12))) return(NULL)
  span$widths <- width
  span$width <- width[[1L]]
  span$uniform <- !is.null(ggplot_common_bar_width(width))
  span
}

ggplot_common_bar_width <- function(widths) {
  first <- widths[[1L]]
  if (all(abs(widths - first) <= sqrt(.Machine$double.eps) * first)) first
}

ggplot_edit_bar_span <- function(rect, span, width, panel, coord) {
  dims <- ggplot_bar_width_dimensions(span, width, panel, coord)
  rows <- if (is.null(span$rows)) seq_along(dims$origin) else span$rows
  rect[[span$axis]][rows] <- grid::unit(dims$origin, "native")
  rect[[span$dimension]][rows] <- grid::unit(dims$dimension, "native")
  rect
}

ggplot_edit_bar_alpha <- function(rect, rows, alpha) {
  for (field in c("fill", "col")) {
    colour <- rep_len(rect$gp[[field]], length(rect$x))
    colour[rows] <- scales::alpha(colour[rows], alpha)
    rect$gp[[field]] <- colour
  }
  attr(rect, "tavotto_bar_alpha") <- TRUE
  rect
}

ggplot_edit_bar_pigment <- function(rect, rows, value, field, fallback) {
  colours <- rep_len(rect$gp[[field]], length(rect$x))
  original <- colours[rows]
  opacity <- grDevices::col2rgb(original, alpha = TRUE)[4L, ] / 255
  missing <- is.na(original)
  if (any(missing)) {
    borders <- rep_len(rect$gp[[fallback]], length(rect$x))[rows][missing]
    fallback <- grDevices::col2rgb(borders, alpha = TRUE)[4L, ] / 255
    opacity[missing] <- ifelse(fallback > 0, fallback, 1)
  }
  value[value == "none"] <- NA_character_
  colours[rows] <- scales::alpha(value, opacity)
  rect$gp[[field]] <- colours
  attr(rect, "tavotto_bar_alpha") <- TRUE
  rect
}

ggplot_edit_bar_fill <- function(rect, rows, value) {
  ggplot_edit_bar_pigment(rect, rows, value, "fill", "col")
}

ggplot_bar_member_keys <- function(data) {
  bounds <- c("xmin", "xmax", "ymin", "ymax")
  if (!all(bounds %in% names(data))) return(rep(NA_character_, nrow(data)))
  coordinates <- lapply(data[bounds], as.numeric)
  valid <- Reduce(`&`, lapply(coordinates, is.finite))
  keys <- do.call(paste, c(lapply(coordinates, function(values) sprintf("%.17g", values)), sep = "/"))
  within_panel <- paste(data$PANEL, keys)
  duplicate <- duplicated(within_panel) | duplicated(within_panel, fromLast = TRUE)
  keys[!valid | duplicate] <- NA_character_
  keys
}

ggplot_apply_bar_member_paint <- function(rect, rows, values, source, hatches) {
  count <- length(rect$x)
  if (length(values$facecolor)) {
    chosen <- !is.na(values$facecolor)
    rect <- ggplot_edit_bar_fill(rect, rows[chosen], values$facecolor[chosen])
  }
  if (length(values$edgecolor)) {
    chosen <- !is.na(values$edgecolor)
    rect <- ggplot_edit_bar_pigment(rect, rows[chosen], values$edgecolor[chosen], "col", "fill")
  }
  if (length(values$linewidth)) {
    chosen <- !is.na(values$linewidth)
    widths <- rep_len(rect$gp$lwd, count)
    widths[rows[chosen]] <- values$linewidth[chosen] / ggplot_lwd_pt
    rect$gp$lwd <- widths
  }
  if (length(values$alpha)) {
    chosen <- !is.na(values$alpha)
    rect <- ggplot_edit_bar_alpha(rect, rows[chosen], values$alpha[chosen])
  }
  if (length(values$visible)) {
    chosen <- !is.na(values$visible)
    visible <- attr(rect, "tavotto_bar_visible", exact = TRUE) %||% rep(TRUE, count)
    visible[rows[chosen]] <- as.logical(values$visible[chosen])
    attr(rect, "tavotto_bar_visible") <- visible
  }
  if (any(names(values) %in% ggplot_bar_hatch_props) ||
      (length(values$alpha) && !is.null(attr(rect, "tavotto_bar_hatching", exact = TRUE)))) {
    rect <- ggplot_record_bar_hatch(rect, rows, values, source, hatches)
  }
  rect
}

ggplot_apply_bar_members <- function(grob, data, layout, panel_id, values, hatches) {
  rect <- ggplot_bar_native_rect(grob)
  if (!ggplot_bar_member_rows_match(rect, data, layout$panel_params[[panel_id]], layout$coord)) {
    stop("Tavotto could not match the R bar rectangles to their data.")
  }
  rect <- ggplot_apply_bar_member_paint(rect, seq_len(nrow(data)), values, data["alpha"], hatches)
  ggplot_draw_bar_hatching(rect)
}

ggplot_bar_member_rows_match <- function(rect, rows, panel, coord) {
  if (!inherits(rect, "rect") || length(rect$x) != nrow(rows) ||
      !identical(as.list(coord)$transform, as.list(ggplot2::CoordCartesian)$transform)) return(FALSE)
  bounds <- coord$transform(rows, panel)
  expected <- list(bounds$xmin, bounds$ymax, bounds$xmax - bounds$xmin, bounds$ymax - bounds$ymin)
  authored_width <- attr(rect, "tavotto_bar_width", exact = TRUE)
  if (!is.null(authored_width)) {
    # A broader written style may already have changed width, using the
    # very same centres. The original bounds are still the row keys.
    span <- ggplot_bar_span(list(panel_params = list(panel), coord = coord), 1L, rows, rect)
    if (is.null(span)) return(FALSE)
    expected[match(span$axis, c("x", "y"))] <- list(rect[[span$axis]])
    expected[match(span$dimension, c("x", "y", "width", "height"))] <- list(rect[[span$dimension]])
  }
  all(mapply(function(actual, wanted) {
    isTRUE(all.equal(as.numeric(actual), as.numeric(wanted), tolerance = 1e-12))
  }, rect[c("x", "y", "width", "height")], expected))
}

ggplot_apply_bar_geometry <- function(rect, rows, layout, panel_id, values, hatches = NULL) {
  rect <- ggplot_bar_native_rect(rect)
  span <- ggplot_bar_span(layout, panel_id, rows, rect)
  if (is.null(span)) stop("Tavotto could not match the original R bar geometry.")
  if (!is.null(values$facecolor)) {
    selected <- which(!is.na(values$facecolor))
    rect <- ggplot_edit_bar_fill(rect, selected, values$facecolor[selected])
  }
  if (!is.null(values$alpha)) {
    selected <- which(!is.na(values$alpha))
    rect <- ggplot_edit_bar_alpha(rect, selected, values$alpha[selected])
  }
  if (any(names(values) %in% ggplot_bar_hatch_props) ||
      (!is.null(values$alpha) && !is.null(attr(rect, "tavotto_bar_hatching", exact = TRUE)))) {
    rect <- ggplot_record_bar_hatch(rect, seq_len(nrow(rows)), values, rows, hatches)
  }
  width <- values[[span$prop]]
  if (is.null(width)) {
    if (length(setdiff(names(values), c("alpha", "facecolor", ggplot_bar_hatch_props)))) stop("Tavotto could not match the original R bar direction.")
    return(ggplot_draw_bar_hatching(rect))
  }
  width <- rep_len(width, length(span$centre))
  selected <- which(!is.na(width))
  original <- span$widths
  original[selected] <- width[selected]
  span$centre <- span$centre[selected]
  span$rows <- selected
  rect <- ggplot_edit_bar_span(rect, span, width[selected], span$panel, span$coord)
  attr(rect, "tavotto_bar_width") <- original
  ggplot_draw_bar_hatching(rect)
}
