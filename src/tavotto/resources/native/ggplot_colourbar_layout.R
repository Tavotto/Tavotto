ggplot_colourbar_directions <- c("vertical", "horizontal")
ggplot_colourbar_extends <- c("neither", "both", "min", "max")
ggplot_colourbar_tip_prefix <- "tavotto-colourbar-end-"
ggplot_colourbar_tip_fraction <- .05
ggplot_colourbar_outline_keys <- c("outline_visible", "outline_width", "outline_color")

ggplot_colourbar_endpoints <- function(params, inverse) {
  values <- params$decor$value
  colours <- params$decor$colour
  if (!is.numeric(values) || length(values) < 2L || any(!is.finite(values)) ||
      !is.character(colours) || length(colours) != length(values) || anyNA(colours)) return(NULL)
  # Guide decorations use transformed units. A descending scale can reverse
  # the data endpoints even when the guide's reverse flag is false.
  native <- tryCatch(suppressWarnings(inverse(values[c(1L, length(values))])),
                     error = function(error) NULL)
  if (!is.numeric(native) || length(native) != 2L || any(!is.finite(native)) ||
      native[[1L]] == native[[2L]]) return(NULL)
  stats::setNames(c(1L, length(values))[order(native)], c("min", "max"))
}

ggplot_stock_colourbar_kind <- function(guide) {
  kind <- class(guide)[[1L]]
  if (kind %in% c("GuideColourbar", "GuideColoursteps")) kind
}

ggplot_binned_colourbar_key_values <- function(params, scale) {
  transform <- scale$get_transformation()
  if (!transform$name %in% c("identity", "log-10") ||
      !is.numeric(params$key$.value) || !length(params$key$.value)) return(NULL)
  parsed <- attr(params$key, "parsed", exact = TRUE)
  edges <- sort(unique(c(parsed$limits %||% scale$get_limits(),
                         parsed$breaks %||% scale$get_breaks())))
  decorated <- c(params$decor$min, utils::tail(params$decor$max, 1L))
  if (!is.numeric(decorated) || length(edges) != length(decorated) ||
      any(!is.finite(edges)) || any(!is.finite(decorated)) || anyDuplicated(decorated)) return(NULL)
  # Unequal, equal-width and reversed guides all place ticks on actual bin
  # boundaries. Match the trained edges before converting back to data units.
  indices <- match(params$key$.value, decorated)
  if (anyNA(indices)) return(NULL)
  transform$inverse(edges[indices])
}

ggplot_binned_colourbar_edges <- function(params, scale) {
  if (!inherits(scale, "ScaleBinned")) return(NULL)
  decor <- params$decor
  centres <- (decor$min + decor$max) / 2
  if (!length(centres) || any(!is.finite(centres)) || anyDuplicated(centres) ||
      !is.character(decor$colour) || anyNA(decor$colour)) return(NULL)
  positions <- order(centres)
  values <- scale$get_transformation()$inverse(sort(scale$get_limits()))
  if (length(values) != 2L || any(!is.finite(values)) || values[[1L]] == values[[2L]]) return(NULL)
  # The guide's reversed coordinates and the scale's transformed direction
  # are independent. Find the actual native colour at each displayed end.
  forward <- decor$min[[1L]] < decor$max[[1L]]
  values <- values[if (forward) c(1L, 2L) else c(2L, 1L)]
  colours <- decor$colour[positions]
  # The two extensions of a single band share a colour but occupy opposite ends.
  tip_colours <- if (length(colours) == 1L) rep(colours, 2L) else colours
  endpoints <- stats::setNames(c(1L, length(tip_colours))[order(values)], c("min", "max"))
  left <- pmin(decor$min, decor$max)[positions]
  right <- pmax(decor$min, decor$max)[positions]
  edges <- c(left, utils::tail(right, 1L))
  preview <- NULL
  if (all(diff(edges) > 0) && abs(edges[[1L]]) < 1e-9 &&
      abs(utils::tail(edges, 1L) - 1) < 1e-9 && all(abs(utils::head(right, -1L) - utils::tail(left, -1L)) < 1e-9)) {
    edges[c(1L, length(edges))] <- c(0, 1)
    reversed <- endpoints[["min"]] != 1L
    preview <- list(
      name = "", custom = TRUE, discrete = TRUE,
      stops = as.list(if (reversed) rev(colours) else colours),
      boundaries = as.list(if (reversed) 1 - rev(edges) else edges)
    )
  }
  list(colours = tip_colours, endpoints = endpoints, preview = preview)
}

ggplot_extend_colourbar <- function(table, direction, extend, endpoints, colours) {
  slot <- which(table$layout$name == "bar")
  if (length(slot) != 1L || is.null(endpoints)) stop("The native R colourbar has no drawable endpoints.")
  horizontal <- identical(direction, "horizontal")
  for (side in intersect(c("min", "max"), if (extend == "both") c("min", "max") else extend)) {
    # Re-read the bar cell after inserting either end. The gtable grows around
    # the native strip, whose length and data-facing tick positions stay intact.
    bar <- table$layout[slot, ]
    endpoint <- endpoints[[side]]
    tip <- as.integer(endpoint != 1L)
    paint <- grid::gpar(fill = colours[[endpoint]], col = NA)
    name <- paste0(ggplot_colourbar_tip_prefix, side)
    if (horizontal) {
      index <- if (tip == 0L) bar$l else bar$r + 1L
      length <- sum(table$widths[bar$l:bar$r]) * ggplot_colourbar_tip_fraction
      table <- gtable::gtable_add_cols(table, length, pos = index - 1L)
      shape <- grid::polygonGrob(x = c(1 - tip, 1 - tip, tip), y = c(0, 1, .5), gp = paint)
      table <- gtable::gtable_add_grob(table, shape, t = bar$t, l = index, b = bar$b, name = name)
    } else {
      index <- if (tip == 1L) bar$t else bar$b + 1L
      length <- sum(table$heights[bar$t:bar$b]) * ggplot_colourbar_tip_fraction
      table <- gtable::gtable_add_rows(table, length, pos = index - 1L)
      shape <- grid::polygonGrob(x = c(0, 1, .5), y = c(1 - tip, 1 - tip, tip), gp = paint)
      table <- gtable::gtable_add_grob(table, shape, t = index, l = bar$l, r = bar$r, name = name)
    }
  }
  table
}

ggplot_colourbar_frame <- function(frame) {
  if (inherits(frame, "zeroGrob")) {
    defaults <- ggplot2::theme_grey()$rect
    width <- defaults$linewidth * ggplot2::.pt * ggplot_lwd_pt
    result <- list(outline_visible = FALSE, outline_width = width)
    ink <- defaults$colour
  } else if (inherits(frame, "rect") && is.numeric(frame$gp$lwd) && length(frame$gp$lwd) == 1L &&
             is.finite(frame$gp$lwd) && frame$gp$lwd >= 0) {
    result <- list(outline_visible = TRUE, outline_width = frame$gp$lwd * ggplot_lwd_pt)
    ink <- frame$gp$col
  } else return(NULL)
  pigment <- ggplot_uniform_pigment(ink)
  if (!is.null(pigment)) result$outline_color <- pigment$rgb
  result
}

ggplot_draw_colourbar_frame <- function(table, slot, original, edit, horizontal) {
  visible <- if (is.null(edit$outline_visible)) original$outline_visible else edit$outline_visible
  if (!visible) {
    table$grobs[[slot]] <- ggplot2::zeroGrob()
    return(table)
  }
  grob <- table$grobs[[slot]]
  if (inherits(grob, "zeroGrob")) {
    grob <- grid::rectGrob(gp = grid::gpar(col = ggplot2::theme_grey()$rect$colour, fill = NA,
                                          lwd = original$outline_width / ggplot_lwd_pt))
  }
  if (!is.null(edit$outline_width)) grob$gp$lwd <- edit$outline_width / ggplot_lwd_pt
  if (!is.null(edit$outline_color)) {
    pigment <- ggplot_uniform_pigment(grob$gp$col)
    grob$gp$col <- ggplot_edit_pigment(edit$outline_color, pigment, NULL, NULL)
  }
  tips <- table$layout[startsWith(table$layout$name, ggplot_colourbar_tip_prefix), ]
  if (nrow(tips)) {
    bar <- table$layout[table$layout$name == "bar", ]
    start <- if (horizontal) any(tips$r < bar$l) else any(tips$t > bar$b)
    end <- if (horizontal) any(tips$l > bar$r) else any(tips$b < bar$t)
    fraction <- ggplot_colourbar_tip_fraction
    a <- start * fraction
    b <- a + 1
    along <- c(if (start) 0, a, b, if (end) b + fraction, b, a) / (b + end * fraction)
    across <- c(if (start) .5, 0, 0, if (end) .5, 1, 1)
    grob <- if (horizontal) grid::polygonGrob(x = along, y = across, gp = grob$gp) else
      grid::polygonGrob(x = across, y = along, gp = grob$gp)
    table$layout[slot, c("t", "l", "b", "r")] <- list(
      min(c(bar$t, tips$t)), min(c(bar$l, tips$l)), max(c(bar$b, tips$b)), max(c(bar$r, tips$r))
    )
    # Put one stroke above the extension fills, without drawing seams across
    # the junctions or changing the data strip and its tick positions.
    table$layout$z[slot] <- max(table$layout$z) + 1
  }
  table$grobs[[slot]] <- grob
  table
}

ggplot_capture_colourbar <- function(guide, key, scale, extend, outline) {
  force(guide)
  force(key)
  force(scale)
  force(extend)
  force(outline)
  ggplot_clone(guide, tavotto_colourbar_base = guide, tavotto_colourbar_extend = extend,
    assemble_drawing = function(self, grobs, layout, sizes, params, elems) {
    table <- guide$assemble_drawing(grobs, layout, sizes, params, elems)
    steps <- if (identical(ggplot_stock_colourbar_kind(guide), "GuideColoursteps")) {
      ggplot_binned_colourbar_edges(params, scale)
    }
    endpoints <- if (is.null(steps)) {
      ggplot_colourbar_endpoints(params, scale$get_transformation()$inverse)
    } else steps$endpoints
    frame <- which(table$layout$name == "frame")
    original <- if (length(frame) == 1L) ggplot_colourbar_frame(table$grobs[[frame]])
    tips <- !is.null(extend) && extend != "neither"
    if (tips) {
      colours <- steps$colours %||% params$decor$colour
      table <- ggplot_extend_colourbar(table, params$direction, extend, endpoints, colours)
    }
    # Source adjustments become the baseline on reopen. Canvas overrides
    # remain separate, even for a hidden frame or a guide with extension tips.
    saved <- params$tavotto_colourbar_outline
    if (!is.null(original) && (length(saved) || length(outline) || (tips && original$outline_visible))) {
      if (length(saved)) original[names(saved)] <- saved
      paint <- saved
      if (length(outline)) paint[names(outline)] <- outline
      table <- ggplot_draw_colourbar_frame(table, frame, original, paint, params$direction == "horizontal")
    }
    attr(table, "tavotto_colourbar") <- list(
      index = key, orientation = params$direction, extend = extend, can_extend = !is.null(endpoints),
      reversed = if (is.null(endpoints)) isTRUE(params$reverse) else endpoints[["min"]] != 1L,
      outline = original, preview = steps$preview
    )
    table
  })
}

ggplot_colourbar_scale <- function(scales, aesthetics) {
  if (!length(aesthetics) || !all(aesthetics %in% c("colour", "fill"))) return(NULL)
  scale <- scales$get_scales(aesthetics[[1L]])
  if (all(vapply(aesthetics, function(channel) {
    identical(scale, scales$get_scales(channel))
  }, logical(1L)))) scale
}

ggplot_colourbar_guides <- function(guides, scales, extensions = NULL, outlines = NULL) {
  actual <- guides$guides
  for (key in names(actual)) {
    guide <- actual[[key]]
    extend <- extensions[[key]]
    if (!is.null(guide$tavotto_colourbar_base)) {
      if (is.null(extend)) extend <- guide$tavotto_colourbar_extend
      guide <- guide$tavotto_colourbar_base
    }
    if (!is.null(ggplot_stock_colourbar_kind(guide)) &&
        identical(as.list(guide)$assemble_drawing, as.list(ggplot2::GuideColourbar)$assemble_drawing)) {
      aesthetic <- guides$params[[key]]$aesthetic
      scale <- ggplot_colourbar_scale(scales, aesthetic)
      if (is.null(scale)) next
      actual[[key]] <- ggplot_capture_colourbar(
        guide, key, scale, extend, outlines[[key]]
      )
    }
  }
  ggplot_clone(guides, guides = actual)
}

ggplot_colourbar_source_scope <- function(guide, params) {
  kind <- ggplot_stock_colourbar_kind(guide)
  if (is.null(kind) || !length(params$aesthetic) ||
      !all(params$aesthetic %in% c("colour", "fill"))) return(NULL)
  title <- params$title
  if (!is.null(title) && (!is.character(title) || length(title) != 1L || is.na(title))) return(NULL)
  list(aesthetics = as.list(sort(params$aesthetic)), position = params$position, title = title,
       kind = kind)
}

ggplot_train_colourbar <- function(guide, params, scale, aesthetics) {
  trained <- guide$train(params = params, scale = scale, aesthetic = aesthetics[[1L]])
  if (is.null(trained)) return(NULL)
  for (channel in aesthetics[-1L]) {
    next_params <- guide$train(params = params, scale = scale, aesthetic = channel)
    if (is.null(next_params) || !identical(trained$hash, next_params$hash)) return(NULL)
    merged <- guide$merge(trained, guide, next_params)
    trained <- merged$params
  }
  trained
}

ggplot_colourbar_key_values <- function(params, scale) {
  if (identical(class(scale)[[1L]], "ScaleBinned")) {
    return(ggplot_binned_colourbar_key_values(params, scale))
  }
  # GuideColourbar stores tick positions in bar coordinates after training.
  # Recover scale values from the same endpoints. The caller also checks the
  # result against every actually drawn label before exposing the editor.
  range <- params$decor$value
  if (!is.numeric(range) || length(range) < 2L || !all(is.finite(range)) ||
      !is.numeric(params$key$.value) || length(params$display) != 1L ||
      !params$display %in% c("gradient", "raster", "rectangles")) {
    return(NULL)
  }
  inset <- 0
  if (params$display != "gradient") {
    if (!is_positive_ggplot_number(params$nbin) || params$nbin <= 1) return(NULL)
    inset <- 0.5 / params$nbin
  }
  endpoints <- range[c(1L, length(range))]
  values <- endpoints[[1L]] + (params$key$.value - inset) / (1 - 2 * inset) * diff(endpoints)
  if (!is.null(scale)) {
    tryCatch(scale$get_transformation()$inverse(values), error = function(error) NULL)
  }
}

ggplot_colourbar_locator_scale <- function(guide, scale) {
  identical(ggplot_stock_colourbar_kind(guide), "GuideColourbar") &&
    identical(class(scale)[[1L]], "ScaleContinuous") &&
    scale$get_transformation()$name %in% c("identity", "log-10") &&
    inherits(scale$labels, "waiver")
}

ggplot_locate_colourbar <- function(guide, params, scale, edit) {
  mode <- ggplot_major_tick_mode(edit)
  fixed <- if (!is.null(edit$major_values)) ggplot_fixed_tick_values(edit$major_values)
  if (!is.character(mode) || length(mode) != 1L || !mode %in% ggplot_major_tick_modes(list()) ||
      !is.null(edit$major_step) || !ggplot_colourbar_locator_scale(guide, scale)) {
    stop("The requested native R colourbar tick positions are unavailable.")
  }
  fix_breaks <- mode == "fixed" && length(fixed) > 0L
  if (fix_breaks || !is.null(params$tavotto_colourbar_locator)) {
    located <- scale
    if (fix_breaks) {
      located <- ggplot_apply_tick_locator(scale, list(major_mode = mode, major_values = fixed))
    }
    trained <- ggplot_train_colourbar(guide, params, located, params$aesthetic)
    if (!is.null(trained)) {
      params <- trained
    } else {
      limits <- sort(located$get_limits())
      breaks <- located$get_breaks(limits)
      if (any(is.finite(breaks) & breaks >= limits[[1L]] & breaks <= limits[[2L]])) {
        stop("The native R colourbar did not accept the requested tick positions.")
      }
      # A stock colourbar with an empty key suppresses the whole guide.
      params$draw_label <- FALSE
      params$theme <- (params$theme %||% ggplot2::theme()) +
        ggplot2::theme(legend.ticks = ggplot2::element_blank())
      params$tavotto_colourbar_no_ticks <- TRUE
    }
  }
  if (!is.null(edit$format)) {
    values <- ggplot_colourbar_key_values(params, scale)
    params <- ggplot_format_guide(params, edit$format, values)
  }
  params
}

ggplot_colourbar_cells <- function(guide) {
  which(guide$layout$name == "bar" | startsWith(guide$layout$name, ggplot_colourbar_tip_prefix))
}

makeContext.tavottoColourbarPosition <- function(x) {
  # Source recipes and canvas overrides reach the same placement on the
  # actual output device, including the pixel-rounded height of a PNG.
  rect <- x$tavotto_colourbar_position
  frame <- grDevices::dev.size("in")
  bounds <- x$layout[ggplot_colourbar_cells(x), ]
  columns <- min(bounds$l):max(bounds$r)
  rows <- min(bounds$t):max(bounds$b)
  size <- rect[3:4] * frame
  width <- grid::convertWidth(sum(x$widths[columns]), "in", valueOnly = TRUE)
  height <- grid::convertHeight(sum(x$heights[rows]), "in", valueOnly = TRUE)
  if (!is_positive_ggplot_number(width) || !is_positive_ggplot_number(height)) {
    stop("The native R colourbar has no positive dimensions.")
  }
  x$widths[columns] <- x$widths[columns] * (size[[1L]] / width)
  x$heights[rows] <- x$heights[rows] * (size[[2L]] / height)
  total <- function(units, indices) {
    if (length(indices)) sum(units[indices]) else grid::unit(0, "in")
  }
  origin <- grid::deviceLoc(grid::unit(0, "npc"), grid::unit(0, "npc"), valueOnly = TRUE)
  xy <- rect[1:2] * frame - c(origin$x, origin$y)
  x$vp <- grid::viewport(
    x = grid::unit(xy[[1L]], "in") - total(x$widths, which(seq_along(x$widths) < min(columns))),
    y = grid::unit(xy[[2L]], "in") - total(x$heights, which(seq_along(x$heights) > max(rows))),
    width = sum(x$widths), height = sum(x$heights), just = c(0, 0), name = x$vp$name
  )
  NextMethod()
}

registerS3method("makeContext", "tavottoColourbarPosition", makeContext.tavottoColourbarPosition,
                 envir = asNamespace("grid"))

ggplot_colourbar_at <- function(guide, rect) {
  if (!inherits(guide$vp, "viewport") || guide$vp$angle != 0) {
    stop("The native R colourbar layout changed during placement.")
  }
  guide$tavotto_colourbar_position <- rect
  if (!inherits(guide, "tavottoColourbarPosition")) {
    class(guide) <- c("tavottoColourbarPosition", class(guide))
  }
  guide
}

ggplot_place_colourbar_guides <- function(guides, positions) {
  if (!length(positions)) return(guides)
  force(positions)
  ggplot_clone(guides, assemble = function(self, ...) {
    boxes <- ggplot2::ggproto_parent(guides, self)$assemble(...)
    for (i in seq_along(boxes)) {
      box <- boxes[[i]]
      if (!inherits(box, "gtable")) next
      for (j in which(box$layout$name == "guides")) {
        guide <- box$grobs[[j]]
        meta <- attr(guide, "tavotto_colourbar", exact = TRUE)
        if (!is.null(meta$index) && !is.null(positions[[meta$index]])) {
          box$grobs[[j]] <- ggplot_colourbar_at(guide, positions[[meta$index]])
        }
      }
      boxes[[i]] <- box
    }
    boxes
  })
}

ggplot_with_colourbar_layout <- function(plot, recipes) {
  original <- plot$guides
  force(recipes)
  plot$guides <- ggplot2::ggproto(NULL, original, build = function(self, scales, ...) {
    built <- ggplot2::ggproto_parent(original, self)$build(scales, ...)
    params <- built$params
    extensions <- list()
    positions <- list()
    for (recipe in recipes) {
      slots <- names(params)[vapply(seq_along(params), function(index) {
        identical(ggplot_colourbar_source_scope(built$guides[[index]], params[[index]]), recipe$scope)
      }, logical(1L))]
      if (length(slots) != 1L) next
      slot <- slots[[1L]]
      if (!is.null(recipe$locator)) {
        scale <- ggplot_colourbar_scale(scales, params[[slot]]$aesthetic)
        params[[slot]] <- ggplot_locate_colourbar(
          built$guides[[slot]], params[[slot]], scale, recipe$locator
        )
        params[[slot]]$tavotto_colourbar_locator <- recipe$locator
      }
      frame <- recipe[intersect(names(recipe), ggplot_colourbar_outline_keys)]
      if (length(frame)) params[[slot]]$tavotto_colourbar_outline[names(frame)] <- frame
      if (!is.null(recipe$orientation)) params[[slot]]$direction <- recipe$orientation
      if (!is.null(recipe$extend)) extensions[[slot]] <- recipe$extend
      if (!is.null(recipe$position)) positions[[slot]] <- recipe$position
    }
    styled <- ggplot_colourbar_guides(ggplot_clone(built, params = params), scales, extensions)
    ggplot_place_colourbar_guides(styled, positions)
  })
  plot
}
