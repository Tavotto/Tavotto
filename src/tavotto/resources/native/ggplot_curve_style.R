ggplot_line_type <- function(value) {
  if (is.numeric(value) && length(value) == 1L && value %in% 1:4) {
    value <- unname(ggplot_line_types[[value]])
  }
  names(ggplot_line_types)[match(value, ggplot_line_types, nomatch = 0L)]
}

ggplot_line_style <- function(target, patch) {
  change <- list()
  max_width <- if (target$interval) 5 else 20
  for (prop in names(patch)) {
    value <- patch[[prop]]
    if (prop == "linewidth" && is_positive_ggplot_number(value) && value >= 0.1 && value <= max_width) {
      change$lwd <- value / ggplot_lwd_pt
    } else if (!target$interval && prop == "linestyle" && is.character(value) && length(value) == 1L &&
               value %in% names(ggplot_line_types)) {
      change$lty <- unname(ggplot_line_types[[value]])
    } else if (prop == "color" && !is.null(target$color) && is.character(value) &&
               length(value) == 1L && !is.na(value) && grepl("^#[0-9A-Fa-f]{6}$", value)) {
      change$col <- if (is.null(target$cap_rows)) scales::alpha(value, target$alpha / 255) else value
    } else if ((target$interval || isTRUE(target$opacity_editable)) && !is.null(target$alpha) &&
               prop == "alpha" && is.numeric(value) && length(value) == 1L &&
               is.finite(value) && value >= 0 && value <= 1) {
      next
    } else if (isTRUE(target$marker_editable) && prop %in% ggplot_curve_marker_props &&
               ggplot_curve_marker_value(prop, value)) {
      next
    } else if (isTRUE(target$visibility_editable) && prop == "visible" &&
               is.logical(value) && length(value) == 1L && !is.na(value)) {
      next
    } else if (!is.null(target$caps) && is.numeric(value) && length(value) == 1L &&
               is.finite(value) &&
               (prop == "capsize" && value >= 0 && value <= 15 ||
                prop == "cap_thickness" && value >= 0.1 && value <= 5)) {
      next
    } else {
      stop("Invalid native R curve style.")
    }
  }
  change
}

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
  name <- line$name
  line <- ggplot_curve_marked_line(line)
  runs <- ggplot_curve_stroke_rows(line, rows, layout, panel, steps)
  if (is.null(runs)) stop("Tavotto could not match the R curve geometry.")
  for (slot in seq_along(runs)) {
    patch <- lapply(values, function(value) unique(value[runs[[slot]]]))
    if (any(lengths(patch) != 1L)) stop("Tavotto found a mixed R curve category.")
    patch <- Filter(function(value) !is.na(value), patch)
    if (!is.null(patch$visible)) patch$visible <- as.logical(patch$visible)
    if (length(patch)) line <- ggplot_curve_style_strokes(line, slot, patch, authored = TRUE, local = local)
  }
  ggplot_draw_curve_markers(line, list(), name)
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
    guide$decor[[key]] <- ggplot_curve_guide_decor(guide$decor[[key]], row, patch)
    guide
  }
  list(key = key, aesthetics = "colour", recipes = recipes, apply = change)
}

ggplot_curve_marker_shapes <- c("None", "o", "s", "D", "^", "v")
ggplot_curve_marker_props <- c("marker", "markersize", "markerfacecolor", "markeredgecolor")

ggplot_curve_marker_value <- function(prop, value) {
  if (length(value) != 1L || anyNA(value)) return(FALSE)
  if (prop == "marker") return(is.character(value) && value %in% ggplot_curve_marker_shapes)
  if (prop == "markersize") return(is.numeric(value) && is.finite(value) && value >= 0 && value <= 20)
  is.character(value) && (value == "none" || grepl("^#[0-9A-Fa-f]{6}$", value))
}

ggplot_curve_marked_line <- function(grob) {
  if (is.null(grob$tavotto_curve_markers)) grob else grob$children[[1L]]
}

ggplot_curve_marker_points <- function(x, y, style, stroke) {
  shape <- style$marker %||% "None"
  size <- style$markersize %||% 6
  if (shape == "None" || size <= 0 || !length(x)) return(NULL)
  opacity <- grDevices::col2rgb(stroke, alpha = TRUE)[4L, 1L] / 255
  if (opacity <= 0) return(NULL)
  pigment <- function(value) {
    if (is.null(value)) stroke else if (value == "none") NA_character_ else scales::alpha(value, opacity)
  }
  fill <- pigment(style$markerfacecolor)
  edge <- pigment(style$markeredgecolor)
  if (is.na(fill) && is.na(edge)) return(NULL)
  gp <- grid::gpar(lwd = 1 / ggplot_lwd_pt, fill = fill, col = edge, linejoin = "mitre")
  # The shared marker size scales a unit path in physical points.
  # Native pch glyphs use different proportions for each shape.
  width <- grid::unit(size, "bigpts")
  pin <- sqrt(.5)
  marker <- switch(shape,
    "o" = grid::circleGrob(x, y, r = width / 2, gp = gp),
    "s" = grid::rectGrob(x, y, width = width, height = width, gp = gp),
    {
      vertices <- switch(shape,
        "D" = list(x = c(0, pin, 0, -pin), y = c(-pin, 0, pin, 0)),
        "^" = list(x = c(0, -.5, .5), y = c(.5, -.5, -.5)),
        "v" = list(x = c(0, .5, -.5), y = c(-.5, .5, .5)))
      id <- rep(seq_along(x), each = length(vertices$x))
      offset <- function(values) grid::unit(rep(values, length(x)) * size, "bigpts")
      grid::polygonGrob(x[id] + offset(vertices$x), y[id] + offset(vertices$y), id = id, gp = gp)
    })
  marker$tavotto_marker_size <- if (shape == "D") size * 2 * pin else size
  marker
}

ggplot_draw_curve_markers <- function(line, style, name) {
  scoped <- line$tavotto_curve_style[ggplot_curve_marker_props]
  scoped <- Filter(Negate(is.null), scoped)
  if (!length(style) && !length(scoped)) return(line)
  # Use each stroke's projected vertices, retaining the layer's data and clip.
  groups <- if (is.null(line$id)) rep.int(1L, length(line$x)) else match(line$id, unique(line$id))
  slots <- unique(groups)
  colour <- rep_len(line$gp$col, length(slots))
  finite <- is.finite(as.numeric(line$x)) & is.finite(as.numeric(line$y))
  marks <- lapply(slots, function(slot) {
    fields <- Filter(function(value) !is.na(value), lapply(scoped, `[[`, slot))
    vertices <- which(finite & groups == slot)
    mark <- ggplot_curve_marker_points(line$x[vertices], line$y[vertices], utils::modifyList(style, fields), colour[[slot]])
    if (!is.null(mark)) mark$name <- paste0("tavotto.curve.markers.", slot)
    mark
  })
  line$name <- "tavotto.curve.stroke"
  children <- do.call(grid::gList, c(list(line), Filter(Negate(is.null), marks)))
  grid::gTree(name = name, children = children, tavotto_curve_markers = style,
              tavotto_curve_marker_sizes = vapply(marks, function(mark) mark$tavotto_marker_size %||% 0, numeric(1L)))
}

ggplot_curve_guide_decor <- function(decor, row, patch) {
  key <- ggplot_curve_guide_style(decor$data, row, patch)
  fields <- patch[intersect(names(patch), ggplot_curve_marker_props)]
  if (length(fields)) {
    for (property in names(fields)) {
      column <- paste0(".tavotto_", property)
      values <- key[[column]] %||% rep(NA, nrow(key))
      values[row] <- fields[[property]]
      key[[column]] <- values
    }
    if (!isTRUE(decor$tavotto_marked_key)) {
      native <- decor$draw_key
      decor$draw_key <- function(data, params, size) {
        line <- native(data, params, size)
        fields <- stats::setNames(lapply(paste0(".tavotto_", ggplot_curve_marker_props),
          function(column) data[[column]]), ggplot_curve_marker_props)
        fields <- Filter(function(value) !is.null(value) && !is.na(value), fields)
        if (!length(fields)) return(line)
        marker <- ggplot_curve_marker_points(grid::unit(.5, "npc"), grid::unit(.5, "npc"), fields, line$gp$col)
        if (is.null(marker)) return(line)
        grid::gTree(children = grid::gList(line, marker))
      }
      decor$tavotto_marked_key <- TRUE
    }
  }
  decor$data <- key
  decor
}

ggplot_apply_curve_marker_styles <- function(grob, rows, layout, panel, style) {
  previous <- grob$tavotto_curve_markers %||% list()
  ggplot_draw_curve_markers(ggplot_curve_marked_line(grob), utils::modifyList(previous, style), grob$name)
}

ggplot_curve_marker_fields <- function(target, patch, effective, pigment, intrinsic) {
  effective <- effective %||% list()
  base <- utils::modifyList(list(marker = "None", markersize = 6,
                                markerfacecolor = intrinsic, markeredgecolor = intrinsic),
                            target$marker_style %||% list())
  defaults <- list(markerfacecolor = pigment, markeredgecolor = pigment)
  current <- utils::modifyList(utils::modifyList(base, defaults[setdiff(names(defaults), names(target$marker_style))]),
                               effective[intersect(names(effective), ggplot_curve_marker_props)])
  fields <- list(
    list(prop = "marker", type = "enum", options = as.list(ggplot_curve_marker_shapes),
         strict_options = TRUE),
    list(prop = "markersize", type = "number", min = 0, max = 20, step = 0.5, unit = "pt"),
    list(prop = "markerfacecolor", type = "color"),
    list(prop = "markeredgecolor", type = "color")
  )
  lapply(fields, function(field) {
    field$value <- current[[field$prop]]
    if (!is.null(patch[[field$prop]])) field$value_original <- base[[field$prop]]
    field
  })
}
