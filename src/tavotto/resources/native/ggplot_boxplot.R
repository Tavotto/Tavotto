# Bind the parts of a native box to already computed boxplot statistics.
ggplot_boxplot_keys <- function(rows) {
  fields <- intersect(c("group", "flipped_aes", "x", "y", "xmin", "xmax", "ymin", "ymax",
                        "lower", "middle", "upper", "xlower", "xmiddle", "xupper",
                        "notchlower", "notchupper", "outliers"),
                      names(rows))
  vapply(seq_len(nrow(rows)), function(i) {
    rlang::hash(lapply(rows[i, fields, drop = FALSE], unname))
  }, character(1L))
}

ggplot_boxplot_layout <- function(grob, rows, layout, panel) {
  if (!inherits(grob, "gTree") || !is.null(grob$vp) || !nrow(rows) ||
      anyNA(rows$group) || anyDuplicated(rows$group)) return(list())
  indices <- order(rows$group)
  if (length(grob$children) != length(indices)) return(list())
  project <- function(x, y, flipped) {
    data <- data.frame(x = x, y = y)
    if (flipped) names(data) <- c("y", "x")
    layout$coord$transform(data, layout$panel_params[[panel]])
  }
  span <- function(x) range(as.numeric(x))
  equal <- function(a, b) isTRUE(all.equal(as.numeric(a), as.numeric(b), tolerance = 1e-10))
  lapply(seq_along(indices), function(i) {
    row <- rows[indices[[i]], , drop = FALSE]
    box <- grob$children[[i]]
    if (!inherits(box, "gTree") || !is.null(box$vp)) return(NULL)
    crossbar <- which(vapply(box$children, inherits, logical(1L), "gTree"))
    if (length(crossbar) != 1L) return(NULL)
    children <- box$children[[crossbar]]$children
    fill <- which(vapply(children, inherits, logical(1L), "polygon"))
    median <- which(vapply(children, inherits, logical(1L), "segments"))
    if (length(fill) != 1L || length(median) != 1L) return(NULL)
    path <- children[[fill]]
    flipped <- isTRUE(row$flipped_aes)
    across <- if (flipped) "y" else "x"
    along <- if (flipped) "x" else "y"
    prefix <- if (flipped) "x" else ""
    width <- c(row[[paste0(across, "min")]], row[[paste0(across, "max")]])
    hinges <- c(row[[paste0(prefix, "lower")]], row[[paste0(prefix, "upper")]])
    middle <- row[[paste0(prefix, "middle")]]
    # Stock crossbars are rectangles, or have two inset vertices on the
    # median. Associate the actual shape to the computed values and group.
    vertices <- length(path$x)
    if (vertices == 11L) {
      notch <- c(row$notchlower, row$notchupper)
      if (length(notch) != 2L || !all(is.finite(notch))) return(NULL)
      values <- c(hinges, notch)
      median_span <- span(path[[across]][c(3L, 8L)])
    } else {
      if (vertices != 5L) return(NULL)
      values <- hinges
      median_span <- span(project(width, rep(middle, 2L), flipped)[[across]])
    }
    location <- project(rep_len(width, length(values)), values, flipped)
    if (!equal(span(path$x), span(location$x)) || !equal(span(path$y), span(location$y))) return(NULL)
    centre <- row[[across]]
    median_line <- ggplot_segment_paths(children[[median]])
    expected <- project(width, rep(middle, 2L), flipped)
    if (!equal(span(median_line[[across]]), median_span) ||
        !equal(span(median_line[[along]]), span(expected[[along]]))) return(NULL)
    parts <- list(body = c(i, crossbar, fill), median = c(i, crossbar, median))
    for (j in which(vapply(box$children, inherits, logical(1L), "segments"))) {
      segment <- ggplot_segment_paths(box$children[[j]])
      whisker_ends <- c(row[[paste0(along, "min")]], hinges, row[[paste0(along, "max")]])
      native_ends <- project(rep(centre, length(whisker_ends)), whisker_ends, flipped)
      component <- if (equal(span(segment[[across]]), span(native_ends[[across]])) &&
                       equal(sort(as.numeric(segment[[along]])), sort(native_ends[[along]]))) "whiskers"
      else if (equal(sort(unique(as.numeric(segment[[along]]))), span(native_ends[[along]])) &&
               diff(span(segment[[across]])) > 0) "staples"
      if (length(component) != 1L || !is.null(parts[[component]])) return(NULL)
      parts[[component]] <- c(i, j)
    }
    points <- which(vapply(box$children, inherits, logical(1L), "points"))
    if (length(points) == 1L && length(row$outliers[[1L]])) {
      outliers <- row$outliers[[1L]]
      predicted <- project(rep(centre, length(outliers)), outliers, flipped)
      dots <- box$children[[points]]
      if (equal(dots$x, predicted$x) && equal(dots$y, predicted$y)) parts$outliers <- c(i, points)
    }
    list(paths = parts, row = indices[[i]])
  })
}

ggplot_box_body_values <- function(body) {
  if (!is.null(body$tavotto_box_paint)) return(body$tavotto_box_paint)
  fill <- ggplot_uniform_pigment(body$gp$fill)
  edge <- ggplot_uniform_pigment(body$gp$col)
  width <- unique(body$gp$lwd) * ggplot_lwd_pt
  if (is.null(fill) || is.null(edge) || length(width) != 1L || !is.finite(width)) return(NULL)
  list(facecolor = fill$rgb, edgecolor = edge$rgb, linewidth = width,
       alpha = if (fill$alpha == edge$alpha) fill$alpha)
}

ggplot_box_body_update <- function(original, edits) {
  for (prop in names(edits)) {
    value <- edits[[prop]]
    valid <- prop %in% names(Filter(Negate(is.null), original)) && switch(prop,
      facecolor = , edgecolor = is.character(value) && length(value) == 1L &&
        !is.na(value) && (value == "none" || grepl("^#[0-9A-Fa-f]{6}$", value)),
      linewidth = is.numeric(value) && length(value) == 1L && is.finite(value) && value >= 0 && value <= 5,
      alpha = is.numeric(value) && length(value) == 1L && is.finite(value) && value >= 0 && value <= 1,
      FALSE)
    if (!valid) stop("Invalid native R box style.")
  }
  utils::modifyList(original, edits %||% list())
}

ggplot_box_body_style <- function(body, edits) {
  current <- ggplot_box_body_update(ggplot_box_body_values(body), edits)
  for (pair in list(c("facecolor", "fill"), c("edgecolor", "col"))) {
    if (!is.null(edits[[pair[[1L]]]]) || !is.null(edits$alpha)) {
      channel <- pair[[2L]]
      body$gp[[channel]] <- ggplot_edit_pigment(current[[pair[[1L]]]],
        ggplot_uniform_pigment(body$gp[[channel]]), edits$alpha, current$alpha)
    }
  }
  if (!is.null(edits$linewidth)) body$gp$lwd <- current$linewidth / ggplot_lwd_pt
  body$tavotto_box_paint <- current
  body
}

ggplot_box_line_target <- function(target, stroke) {
  paint <- ggplot_uniform_pigment(stroke$gp$col)
  authored <- stroke$tavotto_box_stroke
  width <- unique(stroke$gp$lwd) * ggplot_lwd_pt
  style <- ggplot_line_type(unique(stroke$gp$lty))
  if (is.null(paint) || (paint$alpha == 0 && is.null(authored)) ||
      !is_positive_ggplot_number(width) || length(style) != 1L) return(NULL)
  c(target, list(segments = TRUE, interval = FALSE, width = width, style = style,
    color = authored$color %||% paint$rgb,
    alpha = (authored$alpha %||% paint$alpha) * 255,
    opacity_editable = TRUE, visibility_editable = TRUE, visible = authored$visible %||% TRUE))
}

ggplot_box_line_paint <- function(line, target, patch, change = ggplot_line_style(target, patch)) {
  line$gp[names(change)] <- change
  paint <- list(color = patch$color %||% target$color,
                alpha = patch$alpha %||% (target$alpha / 255),
                visible = patch$visible %||% target$visible)
  if (!is.null(patch$color) || !is.null(patch$alpha) || !is.null(patch$visible)) {
    line$gp$col <- scales::alpha(paint$color, if (paint$visible) paint$alpha else 0)
  }
  line$tavotto_box_stroke <- paint
  line
}

ggplot_box_point_values <- function(points) {
  rows <- data.frame(alpha = rep(NA_real_, length(points$x)))
  ggplot_point_fields(points, rows, character())
}

ggplot_apply_boxplot_styles <- function(grob, rows, layout, panel, values, component) {
  boxes <- ggplot_boxplot_layout(grob, rows, layout, panel)
  lookup <- vector("list", nrow(rows))
  for (box in Filter(Negate(is.null), boxes)) lookup[[box$row]] <- box$paths
  for (row in seq_len(nrow(rows))) {
    edit <- Filter(function(value) !is.na(value), lapply(values, `[[`, row))
    if (!length(edit)) next
    path <- lookup[[row]][[component]]
    if (!length(path)) {
      stop("Tavotto could not match the native R box component.")
    }
    part <- ggplot_layer_part(grob, path)
    part <- switch(component,
      body = ggplot_box_body_style(part, edit),
      outliers = {
        alpha <- ggplot_box_point_values(part)$alpha
        points <- ggplot_style_point_grob(part, length(part$x), NULL, edit, edit, alpha)
        if (!is.null(edit$alpha)) points$tavotto_point_alpha <- edit$alpha
        points
      },
      ggplot_box_line_paint(part, ggplot_box_line_target(list(), part), edit))
    grob <- ggplot_replace_layer_part(grob, path, part)
  }
  grob
}

ggplot_box_source_plan <- function(state, target, edit) {
  if (identical(edit$marker, "original")) return(NULL)
  geometry <- list(kind = paste0("box_", target$box_component), facet = target$facet,
                   values = edit, category = list(value = target$box_member))
  ggplot_fixed_layer_source(state, target, edit, NULL, geometry)
}

ggplot_box_targets <- function(built, panels, grobs) {
  targets <- list(lines = list(), points = list(), bodies = list())
  if (is.null(panels) || !ggplot_cartesian_axis_views(built$layout$coord)) return(targets)
  labels <- c(body = "\u7bb1\u4f53", median = "\u4e2d\u4f4d\u7ebf",
              whiskers = "\u987b\u7ebf", staples = "\u987b\u7aef\u5e3d", outliers = "\u79bb\u7fa4\u70b9")
  for (index in seq_along(grobs)) {
    layer <- built$plot$layers[[index]]
    if (!ggplot_stock_geom(layer$geom, "GeomBoxplot")) next
    for (draw in ggplot_panel_draws(panels, grobs[[index]], built$data[[index]])) {
      boxes <- ggplot_boxplot_layout(draw$grob, draw$rows, built$layout, draw$panel_id)
      keys <- ggplot_boxplot_keys(draw$rows)
      suffix <- if (panels$single) "" else paste0(".panel.", draw$panel_id)
      for (i in seq_along(boxes)) {
        box <- boxes[[i]]
        if (is.null(box)) next
        key <- keys[[box$row]]
        for (component in names(box$paths)) {
          path <- box$paths[[component]]
          part <- ggplot_layer_part(draw$grob, path)
          gid <- paste0("layer.", index, suffix, ".box.", i, ".", component)
          target <- list(index = index, slot = draw$slot, child = draw$child, nested = path,
            grob_name = draw$grob$name, facet = draw$facet, panel = draw$panel_id, clip = TRUE,
            context = rlang::hash(list(draw$facet, key, component)),
            box_member = key, box_component = component, box_label = paste(labels[[component]], i))
          if (component == "body") {
            values <- Filter(Negate(is.null), ggplot_box_body_values(part))
            if (length(values)) targets$bodies[[gid]] <- c(target, list(values = values))
          } else if (component == "outliers") {
            count <- length(part$x)
            values <- ggplot_box_point_values(part)
            if (length(values)) targets$points[[gid]] <- c(target, list(count = count, values = values,
                                                                       markers = names(ggplot_point_markers(part$pch))))
          } else {
            target$child <- draw$grob$name
            targets$lines[[gid]] <- ggplot_box_line_target(target, part)
          }
        }
      }
    }
  }
  targets
}
