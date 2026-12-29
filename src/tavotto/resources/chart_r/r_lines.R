# Read the coordinates that the geom actually draws. GeomLine sorts in
# setup_data, GeomPath preserves source order and GeomStep expands at draw time.
read_trace <- function(data, painted, scale, layer) {
  params <- layer$computed_geom_params
  point <- inherits(layer$geom, "GeomPoint")
  need(is.null(params$arrow), "r_line_style")
  painted$.source_row <- seq_len(nrow(painted))
  rows <- suppressWarnings(layer$geom$handle_na(painted, params))
  if (point) {
    rows$shape <- ggplot2:::translate_shape_string(rows$shape)
    need(is.numeric(rows$shape) && all(rows$shape %in% c(0:6, 15:25)), "r_shape_unrecognised")
  } else {
    if (inherits(layer$geom, "GeomStep")) {
      flipped <- isTRUE(params$flipped_aes)
      direction <- params$direction %||% "hv"
      if (flipped) direction <- switch(direction, hv = "vh", vh = "hv", direction)
      rows <- ggplot2::flip_data(rows, flipped)
      rows <- ggplot2:::dapply(rows, "group", ggplot2:::stairstep, direction = direction)
      rows <- ggplot2::flip_data(rows, flipped)
    }
    rows <- rows[order(rows$group), , drop = FALSE]
    rows <- rows[duplicated(rows$group) | duplicated(rows$group, fromLast = TRUE), , drop = FALSE]
  }
  need(nrow(rows) > 0L, "r_missing_values")
  list(original = data, data = rows, point = point, cap = params$lineend %||% "butt",
       join = params$linejoin %||% "round")
}

# Match the trained, merged guide against the *unmodified* aesthetics. Otherwise
# two groups painted the same colour in a copy could trade their series ids.
trace_guide <- function(layer, item, scale, guides) {
  data <- layer$original
  mapped <- intersect(setdiff(names(item$computed_mapping), names(item$aes_params)),
                      c("colour", "linetype", "linewidth", "shape", "size", "fill", "alpha"))
  visible <- if (isFALSE(item$show.legend)) list() else
    Filter(function(g) length(intersect(g$aesthetic, mapped)) > 0L, guides)
  need(length(visible) <= 1L, "r_multiple_legends")
  key <- rep(NA_integer_, nrow(data))
  guide <- list(aesthetic = "", mapped = mapped, levels = character())
  if (length(visible)) {
    spec <- visible[[1L]]
    paints <- intersect(spec$aesthetic, mapped)
    guide$aesthetic <- paints[1L]
    guide$scale <- scale(guide$aesthetic)
    need(!is.null(guide$scale) && guide$scale$is_discrete(), "r_multiple_legends")
    guide$levels <- as.character(spec$key$.value)
    for (i in seq_along(guide$levels)) {
      hit <- rep(TRUE, nrow(data))
      for (name in paints) hit <- hit & data[[name]] %in% spec$key[[name]][i]
      need(!any(hit & !is.na(key)), "r_legend_colours_repeated")
      key[hit] <- i
    }
  }
  # Point groups derived only from x/y categories or an unscaled vector
  # of literal colours are one editable cloud. An explicit group is retained.
  groups <- data$group
  if (layer$point && !"group" %in% names(item$computed_mapping)) {
    if (length(visible)) {
      groups <- key
    } else if (!any(vapply(mapped, function(n) {
      s <- scale(n)
      !is.null(s) && s$is_discrete()
    }, TRUE))) groups[] <- 1L
  }
  drawn <- groups[layer$data$.source_row]
  need(!anyNA(drawn), "r_legend_subset")
  ids <- sort(unique(drawn))
  layer$data$.level <- match(drawn, ids)
  guide$groups <- lapply(ids, function(id) {
    rows <- which(groups == id)
    keys <- unique(na.omit(key[rows]))
    need(length(keys) <= 1L, "r_legend_unrecognised")
    list(groups = as.list(sort(unique(data$group[rows]))), key = if (length(keys)) keys[[1L]])
  })
  membership <- unlist(lapply(guide$groups, function(g) g$groups))
  need(!anyDuplicated(membership), "r_legend_unrecognised")
  if (length(visible)) {
    drawn_keys <- unlist(lapply(guide$groups, function(g) g$key))
    need(setequal(drawn_keys, seq_along(guide$levels)), "r_legend_subset")
  }
  guide$cap <- layer$cap
  guide$join <- layer$join
  layer$guide <- guide
  layer
}

trace_marks <- function(layer) {
  rows <- layer$data
  ink <- function(colours) {
    need(!inherits(colours, "GridPattern") && !is.list(colours), "r_gradient_fill")
    rgba <- grDevices::col2rgb(scales::alpha(colours, rows$alpha), alpha = TRUE)
    list(rgb = sprintf("#%02X%02X%02X", rgba[1L, ], rgba[2L, ], rgba[3L, ]),
         alpha = rgba[4L, ] / 255)
  }
  edge <- ink(rows$colour)
  if (layer$point) fill <- ink(rows$fill)
  lapply(seq_len(nrow(rows)), function(i) {
    common <- list(level = rows$.level[i],
                   x = if (is.finite(rows$x[i])) rows$x[i],
                   y = if (is.finite(rows$y[i])) rows$y[i],
                   colour = edge$rgb[i], alpha = edge$alpha[i])
    style <- if (layer$point) {
      list(shape = as.integer(rows$shape[i]), size = as.numeric(rows$size[i]), stroke = as.numeric(rows$stroke[i]),
           fill = fill$rgb[i], fill_alpha = fill$alpha[i])
    } else {
      list(linewidth = stroke(as.numeric(rows$linewidth[i])), linetype = as.character(rows$linetype[i]))
    }
    c(common, style)
  })
}

line_readers <- function() {
  kinds <- c("category", "linear", "date", "log", "reverse")
  reader <- function(name, geom) list(
    name = name, geoms = geom, x = kinds, y = kinds, flip = geom == "GeomPoint",
    check = function(item) need(!inherits(item$position, c("PositionJitter", "PositionJitterdodge")),
                                "r_geometry_unrecognised"),
    check_data = function(data) need(nrow(data) > 0L, "r_missing_values"),
    read = read_trace, guide = trace_guide, fields = trace_marks,
    scale = function(g) list(groups = g$groups, cap = g$cap, join = g$join),
    locate = function(layer, axes) {
      for (d in c("x", "y")) layer$data[[d]] <- axis_values(layer$data[[d]], axes[[d]]$kind)
      layer
    }
  )
  list(reader("steps", "GeomStep"), reader("lines", "GeomLine"),
       reader("paths", "GeomPath"), reader("points", "GeomPoint"))
}
