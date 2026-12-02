# Reproject the captured positions in original data units. The source's
# stat, group, and position results stay the inputs to the stock geoms.
ggplot_axes_gid <- "axes_0"
ggplot_axis_props <- c("xlim", "ylim", "xscale", "yscale", "invert_x", "invert_y")
ggplot_axis_change_props <- function(axis) {
  stats::setNames(c(paste0(axis, "lim"), paste0(axis, "scale"), paste0("invert_", axis)),
                  c("range", "mode", "inverted"))
}

ggplot_axis_position <- function(panel, axis, values) {
  view <- panel[[axis]]
  if (ggplot_inverted(panel$reverse, axis)) view$reverse(values) else view$rescale(values)
}

ggplot_axis_layers <- function(layers) {
  kinds <- c("GeomPoint", "GeomLine", "GeomPath", "GeomStep", "GeomSmooth", "GeomRibbon",
             "GeomArea", "GeomDensity", ggplot_stat_geometry_kinds, "GeomErrorbar", "GeomErrorbarh", "GeomLinerange",
             "GeomPointrange", "GeomSegment", "GeomBar", "GeomCol",
             "GeomRect", "GeomTile", "GeomRaster", "GeomText", "GeomLabel", "GeomHline", "GeomVline")
  vapply(layers, function(layer) {
    kind <- class(layer$geom)[[1L]]
    if (!kind %in% kinds) return(NA_character_)
    if (!ggplot_stock_geom(layer$geom, kind)) return(NA_character_)
    kind
  }, character(1L))
}

ggplot_cartesian_axis_views <- function(coord) {
  identical(class(coord)[[1L]], "CoordCartesian") &&
    length(coord$reverse) == 1L && coord$reverse %in% c("none", "x", "y", "xy") &&
    (is.null(coord$ratio) || is_positive_ggplot_number(coord$ratio)) &&
    identical(coord$clip, "on")
}

ggplot_stock_secondary_axis <- function(secondary) {
  if (is.null(secondary) || inherits(secondary, "waiver")) return(TRUE)
  if (!identical(class(secondary)[[1L]], "AxisSecondary")) return(FALSE)
  native <- as.list(secondary$tavotto_secondary_base %||% secondary)
  stock <- as.list(ggplot2::dup_axis())
  methods <- c("init", "break_info", "transform_range", "create_scale", "mono_test")
  identical(native[methods], stock[methods]) && is.function(native$trans) && !is.function(native$labels)
}

ggplot_stock_axis_guides <- function(panel) {
  all(vapply(panel$guides$guides, function(guide) {
    class(guide)[[1L]] %in% c("GuideAxis", "GuideNone")
  }, logical(1L))) && !any(vapply(ggplot_axis_names, function(axis) {
    scale <- panel[[axis]]$scale
    !ggplot_stock_secondary_axis(scale$secondary.axis) ||
      any(vapply(list(scale$breaks, scale$labels, scale$minor_breaks, scale$limits),
                 is.function, logical(1L)))
  }, logical(1L)))
}

ggplot_axis_spec <- function(built, panel, kinds, axis, rows = vector("list", length(built$data))) {
  coord <- built$layout$coord
  scale <- panel[[axis]]$scale
  if (!ggplot_stock_secondary_axis(scale$secondary.axis) ||
      (!is.null(scale$limits) && is.null(ggplot_axis_pair(scale$limits)))) return(NULL)
  authored <- !is.null(scale$limits) || !inherits(scale$labels, "waiver") ||
    !inherits(scale$breaks, "waiver") ||
    (!is.null(scale$minor_breaks) && !inherits(scale$minor_breaks, "waiver"))
  trans <- scale$get_transformation()
  projection <- ggplot_projection_training(scale, built$data, built$plot$layers, axis)
  if (is.null(projection)) return(NULL)
  mode <- projection$mode
  range <- ggplot_axis_read_range(scale, panel[[paste0(axis, ".range")]])
  if (is.null(range)) return(NULL)
  trained <- projection$trained
  if (!is.null(projection$temporal)) {
    return(list(mode = mode, range = range, trained = trained, columns = projection$columns,
                options = mode, temporal = projection$temporal))
  }
  columns <- projection$columns
  coords <- Map(function(data, cols, indices) {
    values <- data[cols]
    if (!is.null(indices)) values <- lapply(values, `[`, indices)
    unlist(values, use.names = FALSE)
  }, built$data, columns, rows)
  if (!all(vapply(coords, function(v) is.null(v) || (is.numeric(v) && !is.object(v)), logical(1L)))) {
    return(NULL)
  }
  native <- lapply(coords, function(v) if (length(v)) trans$inverse(v))
  has_infinite <- any(vapply(coords, function(v) any(is.infinite(v)), logical(1L)))
  positive <- !is.null(trained) && all(trained > 0) &&
    all(vapply(native, function(v) all(v[!is.na(v)] > 0 & is.finite(v[!is.na(v)])), logical(1L))) &&
    all(is.na(coord$limits[[axis]]) | coord$limits[[axis]] > 0)
  secondary <- projection$secondary_breaks
  stats <- which(kinds %in% ggplot_stat_geometry_kinds)
  value_axis <- all(vapply(built$data[stats], ggplot_stat_value_axis, logical(1L), axis = axis))
  can_switch <- !is.null(trained) && !has_infinite && !"GeomRaster" %in% kinds &&
    value_axis && !identical(secondary, "custom")
  probability <- positive && all(trained < 1) &&
    all(vapply(native, function(v) all(v[!is.na(v)] < 1), logical(1L))) &&
    all(is.na(coord$limits[[axis]]) | coord$limits[[axis]] < 1)
  options <- if (!can_switch) mode else c(
    "linear", if (mode == "log" || positive) "log", "symlog", "asinh",
    if (mode == "logit" || probability) "logit")
  spec <- list(mode = mode, range = range, trained = trained, columns = columns, options = options)
  if (length(stats)) spec$stat_kinds <- projection$stat_kinds
  if (!is.null(secondary)) spec$secondary_breaks <- secondary
  if (authored) spec$authored <- TRUE
  spec
}

ggplot_axes_target <- function(built, table) {
  layout <- built$layout
  coord <- layout$coord
  slot <- which(table$layout$name == "panel")
  if (length(slot) != 1L || length(layout$panel_params) != 1L ||
      !ggplot_cartesian_axis_views(coord)) return(NULL)
  kinds <- ggplot_axis_layers(built$plot$layers)
  if (!length(kinds) || anyNA(kinds)) return(NULL)
  panel <- layout$panel_params[[1L]]
  if (!ggplot_stock_axis_guides(panel)) return(NULL)
  axes <- lapply(ggplot_axis_names, function(axis) ggplot_axis_spec(built, panel, kinds, axis)) |>
    stats::setNames(ggplot_axis_names) |> Filter(f = Negate(is.null))
  if (!length(axes)) return(NULL)
  # Preserve the saved identities of plots captured before direction was editable.
  identity_axes <- lapply(Filter(function(axis) {
    is.null(axis$temporal) && !isTRUE(axis$authored) && axis$mode != "asinh"
  }, axes), function(axis) {
    # A new option on a previously editable axis must not invalidate saved overrides.
    axis$options <- setdiff(axis$options, "asinh")
    if (axis$mode %in% c("linear", "log")) axis$options <- setdiff(axis$options, c("symlog", "logit"))
    axis
  })
  context <- list(kinds, built$data, identity_axes, coord$limits)
  if (coord$reverse != "none") context <- c(context, list(coord$reverse))
  # Fixed Cartesian plots originally only offered grid and frame controls.
  secondary <- any(vapply(ggplot_axis_names, function(axis) {
    inherits(panel[[axis]]$scale$secondary.axis, "AxisSecondary")
  }, logical(1L)))
  if (!length(identity_axes) || !is.null(coord$ratio) || secondary) context <- ggplot_decoration_context(built)
  write_scale <- ggplot_source_scale_layers(built, kinds)
  late_projection <- length(built$plot$layout$tavotto_facet_view_recipes) > 0L || !write_scale
  authored_axes <- any(vapply(axes, function(axis) isTRUE(axis$authored), logical(1L)))
  source_projection <- (late_projection || authored_axes) &&
    ggplot_source_facet_layout_supported(built$plot$layout) &&
    ggplot_source_facet_scale_supported(built$plot)
  source_groups <- lapply(axes, function(axis) {
    authored <- isTRUE(axis$authored)
    # Replacing a scale would discard its author's breaks, labels and limits.
    needs_late <- source_projection && (late_projection || authored)
    scope <- ggplot_source_axis_group("1", 1L, kinds, (write_scale && !authored) || needs_late)
    if (!is.null(axis$temporal)) {
      if (!ggplot_source_facet_layout_supported(built$plot$layout)) return(NULL)
      scope$scale <- FALSE
      scope$late_projection <- TRUE
    } else if (needs_late) scope$late_projection <- TRUE
    scope
  })
  list(slot = slot, axes = axes, reverse = panel$reverse, source_groups = source_groups,
       source_anchor = rlang::hash(list(kinds, built$data)),
       context = rlang::hash(context))
}

ggplot_aspect_target <- function(built, table, target) {
  slot <- ggplot_cartesian_panel_slot(built, table)
  theme <- built$plot$theme
  layout <- built$layout
  if (is.null(slot) || !identical(class(layout$facet)[[1L]], "FacetNull") ||
      !"ratio" %in% names(formals(ggplot2::coord_cartesian)) ||
      any(lengths(theme[c("aspect.ratio", "panel.widths", "panel.heights")]) > 0L)) return(target)
  panel <- layout$panel_params[[1L]]
  if (!is_positive_ggplot_number(diff(panel$x.range)) ||
      !is_positive_ggplot_number(diff(panel$y.range))) return(target)
  ratio <- layout$coord$ratio
  if (!is.null(ratio) && !is_positive_ggplot_number(layout$coord$aspect(panel))) return(target)
  target <- ggplot_panel_decoration(built, target, slot)
  target$aspect <- if (is.null(ratio)) "auto" else as.character(ratio)
  cell <- table$layout[slot, ]
  background <- which(table$layout$name == "background")
  if (cell$t == cell$b && cell$l == cell$r && is.null(table$vp) && length(background) <= 1L &&
      (!length(background) || inherits(table$grobs[[background]], c("rect", "zeroGrob")))) {
    target$position <- TRUE
  }
  target
}

ggplot_position_rect <- function(raw) {
  value <- unlist(raw, use.names = FALSE)
  if (!is.numeric(value) || length(value) != 4L || any(!is.finite(value)) || any(value[3:4] <= 0)) {
    stop("Native R placement needs a finite position and positive dimensions.")
  }
  value
}

ggplot_cell_device_rect <- function(table, slot) {
  grid::pushViewport(grid::makeContext(table)$vp)
  on.exit(grid::popViewport(), add = TRUE)
  cell <- table$layout[slot, ]
  grid::pushViewport(grid::viewport(layout.pos.row = cell$t:cell$b, layout.pos.col = cell$l:cell$r))
  on.exit(grid::popViewport(), add = TRUE)
  lower <- grid::deviceLoc(grid::unit(0, "npc"), grid::unit(0, "npc"), valueOnly = TRUE)
  upper <- grid::deviceLoc(grid::unit(1, "npc"), grid::unit(1, "npc"), valueOnly = TRUE)
  c(lower$x, lower$y, upper$x - lower$x, upper$y - lower$y)
}

makeContext.tavottoPlotBackground <- function(x) {
  extent <- x$tavotto_background_extent
  origin <- grid::deviceLoc(grid::unit(0, "npc"), grid::unit(0, "npc"), valueOnly = TRUE)
  x$vp <- grid::viewport(
    x = grid::unit(extent[[1L]] - origin$x, "in"),
    y = grid::unit(extent[[2L]] - origin$y, "in"),
    width = grid::unit(extent[[3L]], "in"), height = grid::unit(extent[[4L]], "in"),
    just = c(0, 0), clip = "off"
  )
  NextMethod()
}

registerS3method("makeContext", "tavottoPlotBackground", makeContext.tavottoPlotBackground,
                 envir = asNamespace("grid"))

ggplot_fit_position <- function(position, ratio) {
  rect <- ggplot_position_rect(position) * rep(grDevices::dev.size("in"), 2L)
  if (!is_positive_ggplot_number(ratio)) return(rect)
  size <- rect[3:4]
  fit <- min(size[[1L]], size[[2L]] / ratio) * c(1, ratio)
  c(rect[1:2] + (size - fit) / 2, fit)
}

ggplot_axis_position_layout <- function(table, target, position, layout) {
  if (!isTRUE(target$position)) stop("The requested native R subplot position is unavailable.")
  rect <- ggplot_fit_position(position, layout$coord$aspect(layout$panel_params[[1L]]))
  origin <- rect[1:2]
  size <- rect[3:4]
  background <- which(table$layout$name == "background")
  if (length(background) && inherits(table$grobs[[background]], "rect")) {
    # Keep the plot background at the native location before this override.
    # In an aspect-locked plot that can be narrower than the entire paper.
    grob <- table$grobs[[background]]
    grob$tavotto_background_extent <- ggplot_cell_device_rect(table, background)
    class(grob) <- c("tavottoPlotBackground", class(grob))
    table$grobs[[background]] <- grob
    table$layout$clip[background] <- "off"
  }
  cell <- table$layout[target$slot, ]
  table$widths[cell$l] <- grid::unit(size[[1L]], "in")
  table$heights[cell$t] <- grid::unit(size[[2L]], "in")
  left <- which(seq_along(table$widths) < cell$l)
  below <- which(seq_along(table$heights) > cell$b)
  total <- function(units, indices) {
    if (length(indices)) sum(units[indices]) else grid::unit(0, "in")
  }
  table$vp <- grid::viewport(
    x = grid::unit(origin[[1L]], "in") - total(table$widths, left),
    y = grid::unit(origin[[2L]], "in") - total(table$heights, below),
    width = sum(table$widths), height = sum(table$heights), just = c(0, 0), clip = "off", name = "tavotto-subplot-position"
  )
  table
}

ggplot_plot_rect <- function(bbox) {
  box <- unlist(bbox, use.names = FALSE)
  as.list(c(box[[1L]], 1 - box[[2L]] - box[[4L]], box[3:4]))
}

ggplot_edit_aspect <- function(layout, target, value) {
  if (is.null(target$aspect)) stop("The native R axis aspect is unavailable.")
  if (!is.character(value) || length(value) != 1L || is.na(value)) {
    stop("The native R axis aspect must be auto, equal, or a positive number.")
  }
  if (value == "auto") {
    ratio <- NULL
  } else {
    ratio <- if (value == "equal") 1 else suppressWarnings(as.numeric(value))
    if (!is_positive_ggplot_number(ratio)) stop("The native R axis aspect must be positive and finite.")
  }
  coord <- ggplot_clone(layout$coord, ratio = ratio)
  if (!is.null(ratio) && !is_positive_ggplot_number(coord$aspect(layout$panel_params[[1L]]))) {
    stop("The native R axis aspect cannot be represented at the requested ranges.")
  }
  layout$coord <- coord
  layout
}

ggplot_axis_edits <- function(target, edits) {
  changes <- list()
  for (prop in names(edits)) {
    direction <- startsWith(prop, "invert_")
    axis <- if (direction) substring(prop, 8L) else substr(prop, 1L, 1L)
    spec <- target$axes[[axis]]
    if (is.null(spec) || (!direction && !prop %in% paste0(axis, c("lim", "scale")))) {
      stop("The requested native R axis edit is unavailable.")
    }
    value <- edits[[prop]]
    if (direction) {
      if (!is.logical(value) || length(value) != 1L || is.na(value)) {
        stop("Native R axis direction must be a boolean.")
      }
      changes[[axis]]$inverted <- value
    } else if (endsWith(prop, "lim")) {
      value <- ggplot_axis_pair(value)
      if (is.null(value)) stop("Native R axis limits must be finite and increasing.")
      changes[[axis]]$range <- value
    } else {
      if (!is.character(value) || length(value) != 1L || !value %in% spec$options) {
        stop("This native R axis cannot use the requested scale with its captured data.")
      }
      changes[[axis]]$mode <- value
    }
  }
  changes
}

ggplot_project_axes <- function(built, target, changes) {
  layout <- ggplot_clone(built$layout)
  if (!is.null(layout$coord$tavotto_facet_views)) {
    # A written view already owns the coordinate wrapper. Apply later edits
    # to its stored ranges and directions through the same projection.
    groups <- lapply(names(changes), function(axis) {
      list("1" = list(spec = target$axes[[axis]], rows = lapply(built$data, function(data) seq_len(nrow(data)))))
    }) |> stats::setNames(names(changes))
    built$data <- ggplot_project_facet_positions(
      layout, built$data, groups, lapply(changes, function(change) list("1" = change))
    )
    layout$setup_panel_guides(built$plot$guides, built$plot$layers)
    built$layout <- layout
    return(built)
  }
  limits <- layout$coord$limits
  expand <- layout$coord_params$expand
  inverted <- vapply(ggplot_axis_names, function(axis) ggplot_inverted(target$reverse, axis),
                     logical(1L))
  for (axis in names(changes)) {
    spec <- target$axes[[axis]]
    change <- changes[[axis]]
    if (!is.null(change$inverted)) inverted[[axis]] <- change$inverted
    name <- paste0("panel_scales_", axis)
    projected <- ggplot_project_axis_scale(layout[[name]][[1L]], spec, change)
    layout[[name]] <- list(projected$scale)
    if (!is.null(projected$convert)) {
      kinds <- spec$stat_kinds %||% rep(NA_character_, length(built$data))
      built$data <- Map(function(data, columns, kind) {
        ggplot_convert_axis_data(data, columns, seq_len(nrow(data)), projected$convert, kind)
      }, built$data, spec$columns, kinds)
    }
    if (!is.null(change$range)) {
      limits[[axis]] <- ggplot_coordinate_limit_values(projected$scale, change$range)
      expand[ggplot_axis_expand_sides(axis)] <- FALSE
    }
  }
  reverse <- paste(ggplot_axis_names[inverted], collapse = "")
  if (!nzchar(reverse)) reverse <- "none"
  layout$coord <- ggplot_clone(layout$coord, limits = limits, reverse = reverse)
  layout$coord_params$expand <- expand
  layout$setup_panel_params()
  layout$setup_panel_guides(built$plot$guides, built$plot$layers)
  built$layout <- layout
  built
}

ggplot_axes_bbox <- function(table, slot, frame_pt) {
  on.exit(grid::upViewport(0), add = TRUE)
  viewport <- table$grobs[[slot]]$tavotto_facet_viewport %||% ggplot_cell_name(table$layout[slot, ])
  grid::downViewport(viewport, strict = FALSE)
  bbox <- ggplot_panel_clip(frame_pt)
  if (!all(is.finite(unlist(bbox))) || any(unlist(bbox)[3:4] <= 0)) {
    stop("The native R plotting area could not be measured.")
  }
  bbox
}

measure_ggplot_axes <- function(table, targets, frame_pt) {
  if (!length(targets)) return(list())
  grid::grid.force()
  lapply(targets, function(target) ggplot_axes_bbox(table, target$slot, frame_pt))
}

ggplot_axes_element <- function(gid, target, current, bbox, edits, changes, original_bbox) {
  original <- lapply(names(target$axes), function(axis) {
    spec <- target$axes[[axis]]
    list(mode = spec$mode, range = as.list(spec$range), options = as.list(spec$options),
         inverted = ggplot_inverted(target$reverse, axis))
  }) |> stats::setNames(names(target$axes))
  if (is.null(current)) current <- original
  label <- "\u5b50\u56fe"
  if (length(target$facet)) label <- paste(label, paste(target$facet, collapse = " / "), sep = " \u00b7 ")
  list(gid = gid, role = "axes", label = label, bbox = bbox,
            draggable = FALSE, editable = list(), native_axes = list(
              context = target$context, current = current, original = original,
              edited = as.list(unique(c(names(edits), unlist(lapply(names(changes), function(axis) {
                ggplot_axis_change_props(axis)[names(changes[[axis]])]
              }), use.names = FALSE)))),
              links = lapply(target$links, as.list),
              source_groups = target$source_groups,
              source_frame = target$source_frame,
              source_panel_theme = target$source_panel_theme,
              source_anchor = target$source_anchor,
              source_theme = ggplot_axes_source_theme(target, edits),
              position = if (isTRUE(target$position)) {
                list(current = edits$position %||% ggplot_plot_rect(bbox),
                     original = if (!is.null(edits$position)) ggplot_plot_rect(original_bbox))
              },
              aspect = if (!is.null(target$aspect)) {
                list(original = target$aspect, current = edits$aspect %||% target$aspect)
              },
              grid = if (!is.null(target$grid)) {
                list(original = target$grid$original, edited = edits[intersect(names(edits), ggplot_grid_keys)])
              },
              tick_sides = if (length(target$tick_sides)) {
                list(original = lapply(target$tick_sides, `[[`, "visible"),
                     edited = edits[intersect(names(edits), ggplot_tick_side_keys)])
              },
              background = if (!is.null(target$background)) {
                list(original = target$background$original,
                     current = edits$facecolor %||% target$background$original)
              },
              frame = if (!is.null(target$frame)) {
                edit <- edits[intersect(names(edits), ggplot_frame_keys)]
                list(original = ggplot_frame_value(target$frame, list()),
                     current = ggplot_frame_value(target$frame, edit), edited = edit)
              }))
}

ggplot_rebind_layer_targets <- function(table, targets, before, old_grobs, new_grobs) {
  rebind <- function(target) {
    old <- old_grobs[[target$index]]
    new <- new_grobs[[target$index]]
    previous <- names(before$grobs[[target$slot]]$children)
    old_name <- if (is.character(target$child)) target$child else previous[[target$child]]
    index <- match(old_name, vapply(old, function(grob) grob$name %||% "", character(1L)))
    if (is.na(index) || length(old) != length(new) || !identical(names(old), names(new))) {
      stop("The native R layer changed while adjusting the axes.")
    }
    name <- new[[index]]$name
    child <- which(names(table$grobs[[target$slot]]$children) == name)
    if (length(child) != 1L) stop("The native R layer could not be found after adjusting the axes.")
    if (is.character(target$child)) target$child <- name else target$child <- child
    if (!is.null(target$grob_name)) target$grob_name <- name
    if (length(target$parts)) target$parts <- lapply(target$parts, rebind)
    target
  }
  lapply(targets, rebind)
}

ggplot_axes_values <- function(layout, target, changes) {
  panel <- layout$panel_params[[target$panel %||% 1L]]
  lapply(names(target$axes), function(axis) {
    scale <- panel[[axis]]$scale
    range <- ggplot_axis_read_range(scale, panel[[paste0(axis, ".range")]])
    if (is.null(range)) stop("The native R axis produced an invalid range.")
    requested <- changes[[axis]]$range
    if (!is.null(requested)) {
      if (!isTRUE(all.equal(range, requested, tolerance = 1e-12))) {
        stop("The native R axis did not apply the requested range.")
      }
      range <- requested
    }
    mode <- if (!is.null(ggplot_temporal_axis_unit(scale))) "linear" else {
      ggplot_axis_modes[[scale$get_transformation()$name]]
    }
    inverted <- ggplot_inverted(panel$reverse, axis)
    change <- changes[[axis]]
    if ((!is.null(change$mode) && !identical(change$mode, mode)) ||
        (!is.null(change$inverted) && !identical(change$inverted, inverted))) {
      stop("The native R axis did not apply the requested scale or direction.")
    }
    list(mode = mode, range = as.list(range), inverted = inverted)
  }) |> stats::setNames(names(target$axes))
}

ggplot_minor_tick_fields <- function(defaults, edit) {
  if (is.null(defaults)) return(list())
  options <- c("auto", if (!is.null(defaults$step)) "step")
  fields <- list(
    list(prop = "minor_visible", type = "bool", value = edit$minor_visible %||% defaults$visible),
    list(prop = "minor_mode", type = "enum", value = edit$minor_mode %||% "auto",
         options = as.list(options), strict_options = TRUE)
  )
  format <- list(prop = "minor_format", type = "enum", value = edit$minor_format %||% "none",
                 options = as.list(c("none", ggplot_number_formats)), strict_options = TRUE)
  if (!is.null(edit$minor_format)) format$value_original <- "none"
  fields[[length(fields) + 1L]] <- format
  if (!is.null(edit$minor_visible)) fields[[1L]]$value_original <- defaults$visible
  if (!is.null(edit$minor_mode)) fields[[2L]]$value_original <- "auto"
  if (!is.null(defaults$step)) {
    step <- list(prop = "minor_step", type = "number", min = 0, step = defaults$step / 10,
                 value = edit$minor_step %||% defaults$step)
    if (!is.null(edit$minor_step)) step$value_original <- defaults$step
    fields[[length(fields) + 1L]] <- step
  }
  fields
}

ggplot_tick_side_axes <- c(bottom = "x", top = "x", left = "y", right = "y")
ggplot_tick_side_keys <- paste0("ticks_", names(ggplot_tick_side_axes))

ggplot_mark_elements <- function(params, theme) {
  guide <- ggplot2::GuideAxis
  elements <- guide$setup_elements(guide$setup_params(params), guide$elements, theme)
  elements[c("ticks", "minor", "major_length", "minor_length")]
}

ggplot_tick_side_target <- function(built, table, target) {
  slot <- ggplot_cartesian_panel_slot(built, table)
  if (is.null(slot)) return(target)
  guides <- built$layout$panel_params[[1L]]$guides
  positions <- vapply(guides$params, function(params) params$position %||% "", character(1L))
  if (anyDuplicated(positions) || !all(names(ggplot_tick_side_axes) %in% positions)) return(target)
  sides <- list()
  for (side in names(ggplot_tick_side_axes)) {
    axis <- ggplot_tick_side_axes[[side]]
    index <- match(side, positions)
    params <- guides$params[[index]]
    suffix <- paste(axis, side, sep = ".")
    if (identical(class(guides$guides[[index]])[[1L]], "GuideAxis") &&
        identical(params$aesthetic, axis) &&
        (is.null(params$theme_suffix) || identical(params$theme_suffix, suffix))) {
      paint <- ggplot_mark_elements(params, built$plot$theme)
      sides[[side]] <- list(index = index, visible = inherits(paint$ticks, "element_line"))
    }
  }
  for (side in setdiff(names(ggplot_tick_side_axes), names(sides))) {
    index <- match(side, positions)
    if (!identical(class(guides$guides[[index]])[[1L]], "GuideNone")) next
    axis <- ggplot_tick_side_axes[[side]]
    opposite <- setdiff(names(ggplot_tick_side_axes)[ggplot_tick_side_axes == axis], side)
    source <- sides[[opposite]]$index
    if (is.null(source)) next
    key <- guides$params[[source]]$key
    cross <- setdiff(ggplot_axis_names, axis)
    if (!is.data.frame(key) || !nrow(key) || !all(c(axis, cross) %in% names(key)) ||
        length(unique(key[[cross]])) != 1L || !all(key[[cross]] %in% c(0, 1))) next
    sides[[side]] <- list(index = index, visible = FALSE, mirror = source)
  }
  if (!length(sides)) return(target)
  target <- ggplot_panel_decoration(built, target, slot)
  target$tick_sides <- stats::setNames(sides, paste0("ticks_", names(sides)))
  target
}

ggplot_apply_tick_sides <- function(sides, edit, guides, params, theme) {
  source_params <- params
  source_guides <- guides
  for (prop in names(edit)) {
    spec <- sides[[prop]]
    value <- edit[[prop]]
    if (is.null(spec) || !is.logical(value) || length(value) != 1L || is.na(value)) {
      stop("The requested native R tick side is unavailable.")
    }
    side <- sub("^ticks_", "", prop)
    axis <- ggplot_tick_side_axes[[side]]
    suffix <- paste(axis, side, sep = ".")
    mark_fields <- paste(c("axis.ticks", "axis.minor.ticks", "axis.ticks.length",
                           "axis.minor.ticks.length"), suffix, sep = ".")
    index <- spec$index
    current <- params[[index]]
    mirror <- spec$mirror
    if (!is.null(mirror) && !value) next
    ref <- if (is.null(mirror)) current else source_params[[mirror]]
    paint <- ggplot_mark_elements(ref, theme)
    if (!is.null(mirror)) {
      # The primary guide has already been projected and edited. Reflect only
      # its perpendicular coordinate so the other side shares the same marks.
      current <- ref
      current$position <- side
      current$theme_suffix <- NULL
      current$title <- NULL
      cross <- setdiff(ggplot_axis_names, axis)
      current$key[[cross]] <- 1 - current$key[[cross]]
      guides[[index]] <- source_guides[[mirror]]
    }
    if (value && !inherits(paint$ticks, "element_line")) {
      fallback <- ggplot_mark_elements(list(position = side), ggplot2::theme_grey())
      paint$ticks <- fallback$ticks
      paint$ticks$inherit.blank <- FALSE
    }
    marks <- if (value) paint else rep(list(ggplot2::element_blank()), 2L)
    elements <- stats::setNames(marks, mark_fields[seq_along(marks)])
    if (!is.null(mirror)) {
      for (style in c("axis.title", "axis.text", "axis.line")) {
        elements[[paste(style, suffix, sep = ".")]] <- ggplot2::element_blank()
      }
    }
    patch <- do.call(ggplot2::theme, elements)
    current$theme <- if (is.null(current$theme)) patch else current$theme + patch
    params[[index]] <- current
  }
  list(guides = guides, params = params)
}

ggplot_grid_keys <- c("grid_x", "grid_y", "grid_color", "grid_linestyle", "grid_linewidth", "grid_alpha")
ggplot_grid_cells <- c(grid_x = "panel.grid.major.x", grid_y = "panel.grid.major.y",
                       minor_x = "panel.grid.minor.x", minor_y = "panel.grid.minor.y")

ggplot_cartesian_panel_slot <- function(built, table) {
  layout <- built$layout
  slot <- which(table$layout$name == "panel")
  if (length(slot) == 1L && length(layout$panel_params) == 1L &&
      identical(class(layout$coord)[[1L]], "CoordCartesian")) slot
}

ggplot_decoration_context <- function(built) {
  # Keep the identity of decoration-only targets already saved by grid editing.
  list("grid", built$data, built$layout$coord$limits)
}

ggplot_panel_decoration <- function(built, target, slot) {
  if (!is.null(target)) return(target)
  list(slot = slot, axes = list(), context = rlang::hash(ggplot_decoration_context(built)))
}

ggplot_grid_target <- function(built, table, target, slot = ggplot_cartesian_panel_slot(built, table),
                               theme = built$plot$theme) {
  if (is.null(slot)) return(target)
  lines <- lapply(ggplot_grid_cells, ggplot2::calc_element, theme = theme)
  if (!all(vapply(lines, function(line) {
    inherits(line, "element_blank") || identical(class(line), class(ggplot2::element_line()))
  }, logical(1L)))) return(target)
  visible <- !vapply(lines, inherits, logical(1L), "element_blank")
  major <- ggplot2::calc_element("panel.grid.major", theme)
  if (inherits(major, "element_blank")) major <- ggplot2::calc_element("line", theme)
  major_pigment <- if (identical(class(major), class(ggplot2::element_line()))) {
    ggplot_uniform_pigment(major$colour)
  }
  hidden_major <- which(!visible & seq_along(lines) <= 2L)
  if (length(hidden_major) && is.null(major_pigment)) return(target)
  for (i in hidden_major) lines[[i]] <- major
  paints <- lapply(lines, function(line) {
    if (!inherits(line, "element_blank")) ggplot_uniform_pigment(line$colour)
  })
  if (any((visible | seq_along(lines) <= 2L) & lengths(paints) == 0L)) return(target)
  preferred <- if (visible[[2L]] && !visible[[1L]]) 2L else 1L
  line <- lines[[preferred]]
  pigment <- paints[[preferred]]
  if (length(line$linetype) != 1L || is.na(line$linetype) ||
      length(line$linewidth) != 1L || !is.finite(line$linewidth)) return(target)
  native_types <- c("blank", "solid", "dashed", "dotted", "dotdash", "longdash", "twodash")
  linetype <- line$linetype
  if (is.numeric(linetype) && linetype %in% 0:6) linetype <- native_types[[linetype + 1L]]
  name <- names(ggplot_line_types)[match(linetype, ggplot_line_types)]
  if (is.na(name)) name <- as.character(linetype)
  target <- ggplot_panel_decoration(built, target, slot)
  target$grid <- list(lines = lines, paints = paints, visible = visible, major = major,
                      major_pigment = major_pigment, original = list(
    grid_x = visible[[1L]], grid_y = visible[[2L]], grid_color = pigment$rgb,
    grid_linestyle = name, grid_linewidth = line$linewidth * ggplot2::.pt * ggplot_lwd_pt,
    grid_alpha = pigment$alpha))
  target
}

ggplot_grid_paint <- function(line, pigment, edit) {
  if (!is.null(edit$grid_color) || !is.null(edit$grid_alpha)) {
    colour <- edit$grid_color %||% line$colour
    if (identical(colour, "none")) colour <- NA_character_
    alpha <- edit$grid_alpha %||% pigment$alpha
    line$colour <- scales::alpha(colour, alpha)
  }
  if (!is.null(edit$grid_linestyle)) line$linetype <- unname(ggplot_line_types[[edit$grid_linestyle]])
  if (!is.null(edit$grid_linewidth)) line$linewidth <- edit$grid_linewidth / (ggplot2::.pt * ggplot_lwd_pt)
  line$inherit.blank <- FALSE
  line
}

ggplot_grid_replacements <- function(grid, edit) {
  if (is.null(grid)) stop("The requested native R grid edit is unavailable.")
  for (prop in names(edit)) {
    value <- edit[[prop]]
    finite_number <- is.numeric(value) && length(value) == 1L && is.finite(value)
    valid <- switch(prop,
      grid_x = , grid_y = is.logical(value) && length(value) == 1L && !is.na(value),
      grid_color = is.character(value) && length(value) == 1L && !is.na(value) &&
        (value == "none" || grepl("^#[0-9A-Fa-f]{6}$", value)),
      grid_linestyle = is.character(value) && length(value) == 1L &&
        value %in% names(ggplot_line_types),
      grid_linewidth = finite_number && value >= .1 && value <= 10,
      grid_alpha = finite_number && value >= 0 && value <= 1,
      FALSE)
    if (!valid) stop("Invalid native R grid style.")
  }
  replacements <- list()
  styled <- any(c("grid_color", "grid_alpha", "grid_linewidth", "grid_linestyle") %in% names(edit))
  for (i in seq_along(grid$lines)) {
    toggle <- if (i <= 2L) edit[[names(ggplot_grid_cells)[[i]]]]
    if (!styled && is.null(toggle)) next
    visible <- toggle %||% grid$visible[[i]]
    if (visible) {
      replacements[[ggplot_grid_cells[[i]]]] <- ggplot_grid_paint(grid$lines[[i]], grid$paints[[i]], edit)
    } else if (i <= 2L) {
      replacements[[ggplot_grid_cells[[i]]]] <- ggplot2::element_blank()
    }
  }
  if (styled && !is.null(grid$major_pigment)) {
    # A blank child hides one direction without discarding its shared paint.
    replacements$panel.grid.major <- ggplot_grid_paint(grid$major, grid$major_pigment, edit)
  }
  replacements
}

ggplot_grid_theme <- function(theme, grid, edit) {
  theme + do.call(ggplot2::theme, ggplot_grid_replacements(grid, edit))
}

ggplot_source_theme_elements <- function(elements, edits, count) {
  if (!length(edits) || !length(elements)) return(NULL)
  attrs <- c("colour", "linewidth", "linetype", "linejoin", "inherit.blank")
  mapped <- lapply(elements, function(element) {
    if (inherits(element, "element_blank")) return(list(kind = "element_blank", fields = NULL))
    kind <- if (inherits(element, "element_line")) "element_line" else "element_rect"
    if (kind == "element_line" && !is.null(element$arrow) && !identical(element$arrow, FALSE)) return(NULL)
    keys <- c(attrs, if (kind == "element_line") c("lineend", "arrow", "arrow.fill") else "fill")
    fields <- lapply(keys, function(key) S7::prop(element, key)) |> stats::setNames(keys)
    fields <- Filter(Negate(is.null), fields)
    if (any(vapply(fields[setdiff(names(fields), c("colour", "arrow.fill", "fill"))], anyNA, logical(1L)))) {
      return(NULL)
    }
    list(kind = kind, fields = fields)
  })
  if (any(lengths(mapped) == 0L)) return(NULL)
  list(total = count, edited = edits, elements = mapped)
}

ggplot_axes_source_theme <- function(target, edits) {
  grid <- edits[intersect(names(edits), ggplot_grid_keys)]
  frame <- edits[intersect(names(edits), ggplot_frame_keys)]
  background <- edits[intersect(names(edits), "facecolor")]
  count <- target$source_theme_count %||% 1L
  themes <- list()
  if (length(grid) && !is.null(target$grid)) {
    themes$grid <- ggplot_source_theme_elements(ggplot_grid_replacements(target$grid, grid), grid, count)
  }
  if (length(background) && !is.null(target$background)) {
    style <- ggplot_background_style(target$background, background$facecolor)
    themes$background <- ggplot_source_theme_elements(list(panel.background = style), background, count)
  }
  if (length(frame)) {
    rect <- ggplot_frame_source_rect(target$frame, frame)
    if (!is.null(rect)) themes$frame <- ggplot_source_theme_elements(list(panel.border = rect), frame, count)
  }
  if (length(themes)) themes
}

ggplot_facet_axis_groups <- function(built, cells) {
  layout <- built$layout
  kinds <- ggplot_axis_layers(built$plot$layers)
  if (!ggplot_cartesian_axis_views(layout$coord) || !length(kinds) || anyNA(kinds) ||
      !all(vapply(layout$panel_params, ggplot_stock_axis_guides, logical(1L)))) return(list())
  ids <- as.character(cells$PANEL)
  result <- lapply(ggplot_axis_names, function(axis) {
    scales <- cells[[paste0("SCALE_", toupper(axis))]]
    panel_groups <- split(as.integer(ids), scales)
    scale_by_panel <- stats::setNames(scales, ids)
    layer_groups <- lapply(built$data, function(data) {
      split(seq_len(nrow(data)), scale_by_panel[as.character(data$PANEL)])
    })
    groups <- lapply(names(panel_groups), function(key) {
      panels <- panel_groups[[key]]
      panel <- layout$panel_params[[panels[[1L]]]]
      rows <- lapply(layer_groups, function(groups) groups[[key]] %||% integer())
      spec <- ggplot_axis_spec(built, panel, kinds, axis, rows)
      if (is.null(spec)) return(NULL)
      list(spec = spec, panels = panels, rows = rows)
    })
    stats::setNames(groups, names(panel_groups)) |> Filter(f = Negate(is.null))
  })
  stats::setNames(result, ggplot_axis_names)
}

ggplot_facet_axis_edits <- function(targets, edits) {
  groups <- list()
  for (gid in intersect(names(edits), setdiff(names(targets), ggplot_axes_gid))) {
    target <- targets[[gid]]
    changes <- ggplot_axis_edits(target, edits[[gid]][intersect(names(edits[[gid]]), ggplot_axis_props)])
    for (axis in names(changes)) {
      id <- target$groups[[axis]]
      current <- groups[[axis]][[id]]
      for (field in names(changes[[axis]])) {
        value <- changes[[axis]][[field]]
        if (!is.null(current[[field]]) && !identical(current[[field]], value)) {
          stop("Shared native R axes cannot take conflicting values.")
        }
        current[[field]] <- value
      }
      groups[[axis]][[id]] <- current
    }
  }
  groups
}

ggplot_facet_axis_changes <- function(target, changes) {
  groups <- target$groups
  lapply(names(groups), function(axis) changes[[axis]][[groups[[axis]]]]) |>
    stats::setNames(names(groups)) |> Filter(f = Negate(is.null))
}

ggplot_project_facet_axes <- function(built, groups, changes) {
  layout <- ggplot_clone(built$layout)
  built$data <- ggplot_project_facet_positions(layout, built$data, groups, changes)
  layout$setup_panel_guides(built$plot$guides, built$plot$layers)
  built$layout <- layout
  built
}

ggplot_source_scale_layers <- function(built, kinds) {
  if (!length(kinds) || !all(kinds %in% c("GeomPoint", "GeomLine", "GeomPath"))) return(FALSE)
  all(vapply(built$plot$layers, function(layer) {
    identical(class(layer$stat)[[1L]], "StatIdentity") &&
      identical(class(layer$position)[[1L]], "PositionIdentity")
  }, logical(1L)))
}

ggplot_source_axis_group <- function(group, total, kinds, write_scale) {
  list(group = group, total = total, range = TRUE, direction = TRUE,
       scale = write_scale, raster = "GeomRaster" %in% kinds)
}

# Keep the original gtable tracks. Only the selected facet and the axis or
# strip cells it actually owns move, so sibling panels keep their layout.
ggplot_facet_position_targets <- function(built, table, targets, panel_slots) {
  facet <- built$plot$facet
  if (!ggplot_stock_panel_facet(facet) || !is.null(table$vp) ||
      !ggplot_cartesian_axis_views(built$layout$coord)) return(targets)
  group_strips <- inherits(facet, "FacetGrid")
  cells <- table$layout[panel_slots, , drop = FALSE]
  rownames(cells) <- names(panel_slots)
  supported <- function(slot) {
    vp <- table$grobs[[slot]]$vp
    table$layout$clip[[slot]] == "off" && (is.null(vp) || (inherits(vp, "viewport") && vp$angle == 0))
  }
  for (gid in names(targets)) {
    if (supported(panel_slots[[gid]])) {
      targets[[gid]]$position <- TRUE
      targets[[gid]]$facet_ratio <- built$plot$theme$aspect.ratio
    }
  }
  for (side in c("top", "bottom", "left", "right")) {
    slots <- grep(paste0("^(axis|strip)-", substring(side, 1L, 1L), "-"), table$layout$name)
    for (slot in slots) {
      if (inherits(table$grobs[[slot]], "zeroGrob")) next
      cell <- table$layout[slot, ]
      if (group_strips && startsWith(cell$name, "strip-")) {
        # A grid strip labels its entire row or column. Keep a shared
        # strip in its own track when one of those facets moves.
        if (sum(ggplot_facet_track_members(cell, cells, side)) > 1L) next
      }
      gid <- ggplot_tick_facet_owner(cell, cells, side)
      if (is.null(gid) || !isTRUE(targets[[gid]]$position)) next
      if (!supported(slot)) {
        targets[[gid]]$position <- FALSE
        next
      }
      targets[[gid]]$facet_position_cells[[as.character(slot)]] <- side
    }
  }
  targets
}

makeContext.tavottoFacetPosition <- function(x) {
  origin <- grid::deviceLoc(grid::unit(0, "npc"), grid::unit(0, "npc"), valueOnly = TRUE)
  rect <- x$tavotto_facet_position
  viewport <- grid::viewport(
    x = grid::unit(rect[[1L]] - origin$x, "in"), y = grid::unit(rect[[2L]] - origin$y, "in"),
    width = grid::unit(rect[[3L]], "in"), height = grid::unit(rect[[4L]], "in"),
    just = c(0, 0), name = x$tavotto_facet_viewport
  )
  x$vp <- if (is.null(x$vp)) viewport else grid::vpStack(viewport, x$vp)
  NextMethod()
}

registerS3method("makeContext", "tavottoFacetPosition", makeContext.tavottoFacetPosition,
                 envir = asNamespace("grid"))

ggplot_move_facet_cell <- function(table, slot, rect) {
  grob <- table$grobs[[slot]]
  grob$tavotto_facet_position <- rect
  grob$tavotto_facet_viewport <- paste0("tavotto-facet-position-", slot)
  class(grob) <- c("tavottoFacetPosition", class(grob))
  table$grobs[[slot]] <- grob
  table
}

ggplot_facet_position_layout <- function(table, target, position, layout) {
  if (!isTRUE(target$position)) stop("The requested native R facet position is unavailable.")
  panel <- layout$panel_params[[target$panel]]
  ratio <- target$facet_ratio %||% layout$coord$aspect(panel)
  rect <- ggplot_fit_position(position, ratio)
  original <- ggplot_cell_device_rect(table, target$slot)
  shift <- rect - original
  for (cell in names(target$facet_position_cells)) {
    slot <- as.integer(cell)
    side <- target$facet_position_cells[[cell]]
    part <- ggplot_cell_device_rect(table, slot)
    part[1:2] <- part[1:2] + shift[1:2]
    if (side %in% c("top", "bottom")) {
      part[[3L]] <- rect[[3L]]
      if (side == "top") part[[2L]] <- part[[2L]] + shift[[4L]]
    } else {
      part[[4L]] <- rect[[4L]]
      if (side == "right") part[[1L]] <- part[[1L]] + shift[[3L]]
    }
    table <- ggplot_move_facet_cell(table, slot, part)
  }
  ggplot_move_facet_cell(table, target$slot, rect)
}

ggplot_faceted_axes_targets <- function(built, table, panels, axis_groups) {
  if (is.null(panels) || panels$single || !identical(as.list(built$layout$coord)$render_bg,
                                                    as.list(ggplot2::CoordCartesian)$render_bg)) return(list())
  cells <- panels$cells
  ids <- as.integer(as.character(cells$PANEL))
  # The stock facets name gtable panels by physical column and row. Their
  # order in the gtable can differ from the order of native PANEL ids.
  slots <- ggplot_facet_panel_slots(table, cells)
  if (anyNA(slots) || anyDuplicated(slots) ||
      !identical(sort(ids), seq_along(built$layout$panel_params))) return(list())
  totals <- lapply(ggplot_axis_names, function(axis) {
    length(unique(cells[[paste0("SCALE_", toupper(axis))]]))
  }) |> stats::setNames(ggplot_axis_names)
  kinds <- ggplot_axis_layers(built$plot$layers)
  scoped_source <- ggplot_source_facet_layout_supported(built$plot$layout)
  write_scale <- if (scoped_source) ggplot_source_facet_scale_supported(built$plot) else
    ggplot_source_scale_layers(built, kinds)
  source_anchor <- if (any(lengths(axis_groups) > 0L)) rlang::hash(list(kinds, built$data, cells))
  context <- rlang::hash(ggplot_decoration_context(built))
  targets <- lapply(seq_along(ids), function(i) {
    slot <- slots[[i]]
    if (!inherits(table$grobs[[slot]], "gTree")) return(NULL)
    facet <- lapply(cells[i, panels$facets, drop = FALSE], as.character)
    target <- list(slot = slot, panel = ids[[i]], facet = unlist(facet, use.names = FALSE),
                   context = rlang::hash(list(context, facet)))
    if (!is.null(source_anchor)) target$source_anchor <- rlang::hash(list(source_anchor, facet))
    target$reverse <- built$layout$panel_params[[ids[[i]]]]$reverse
    target$source_theme_count <- length(ids)
    for (axis in names(axis_groups)) {
      group_id <- as.character(cells[[paste0("SCALE_", toupper(axis))]][[i]])
      group <- axis_groups[[axis]][[group_id]]
      if (is.null(group)) next
      target$axes[[axis]] <- group$spec
      target$groups[[axis]] <- group_id
      scope <- ggplot_source_axis_group(group_id, totals[[axis]], kinds, write_scale)
      if (!is.null(group$spec$temporal)) {
        if (!scoped_source) next
        scope$scale <- FALSE
      }
      if (scoped_source) scope$facet <- facet
      target$source_groups[[axis]] <- scope
    }
    panel <- table$grobs[[slot]]
    child <- ggplot_facet_grill(panel)
    if (!is.null(child)) {
      authored <- panel$children[[child]]$tavotto_panel_theme
      theme <- authored %||% built$plot$theme
      target$panel_theme <- authored
      if (ggplot_stock_panel_facet(built$plot$facet)) {
        target$source_panel_theme <- list(facet = facet, authored = !is.null(authored))
      }
      target <- ggplot_grid_target(built, table, target, slot, theme)
      # An opaque top grill would cover the data marks.
      if (!isTRUE(theme$panel.ontop)) {
        target <- ggplot_background_target(built, table, target, slot, theme)
      }
    }
    target <- ggplot_frame_target(built, table, target, slot, panel_only = TRUE, source_facet = facet)
    if (!all(vapply(target[c("axes", "grid", "background", "frame")], is.null, logical(1L)))) target
  })
  targets <- stats::setNames(targets, paste0("axes_", ids)) |> Filter(f = Negate(is.null))
  for (axis in names(axis_groups)) {
    for (group in axis_groups[[axis]]) {
      peers <- intersect(paste0("axes_", group$panels), names(targets))
      if (length(peers) < 2L) next
      # A star keeps the alias manifest linear in the number of facet panels.
      targets[[peers[[1L]]]]$links[[axis]] <- peers[-1L]
      for (gid in peers[-1L]) targets[[gid]]$links[[axis]] <- peers[[1L]]
    }
  }
  ggplot_facet_position_targets(built, table, targets, stats::setNames(slots, paste0("axes_", ids)))
}

ggplot_edit_facet_axes <- function(table, layout, theme, target, edit) {
  if (!all(names(edit) %in% c(ggplot_grid_keys, ggplot_frame_keys, "facecolor"))) {
    stop("The requested native R facet axis edit is unavailable.")
  }
  grid <- edit[intersect(names(edit), ggplot_grid_keys)]
  if (length(grid) || !is.null(edit$facecolor)) {
    theme <- target$panel_theme %||% theme
    if (length(grid)) theme <- ggplot_grid_theme(theme, target$grid, grid)
    if (!is.null(edit$facecolor)) {
      theme <- theme + ggplot2::theme(panel.background = ggplot_background_style(target$background, edit$facecolor))
    }
    table <- ggplot_replace_facet_grill(table, target$slot, layout$coord,
                                        layout$panel_params[[target$panel]], theme)
  }
  frame <- edit[intersect(names(edit), ggplot_frame_keys)]
  if (length(frame)) {
    ggplot_validate_frame_edits(target$frame, frame)
    table <- ggplot_frame_edit(table, target$slot, target$frame$fallback, frame, panel_only = TRUE)
  }
  table
}
