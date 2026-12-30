point_shapes <- function(shapes) {
  symbols <- tryCatch(ggplot2:::translate_shape_string(shapes), error = function(e) NULL)
  need(is.numeric(symbols) && all(symbols %in% c(0:6, 15:25)), "r_shape_unrecognised")
  symbols
}

# Read the coordinates that the geom actually draws. GeomLine sorts in
# setup_data, GeomPath preserves source order and GeomStep expands at draw time.
read_trace <- function(data, painted, scale, layer) {
  params <- layer$computed_geom_params
  point <- inherits(layer$geom, "GeomPoint")
  need(is.null(params$arrow), "r_line_style")
  painted$.source_row <- seq_len(nrow(painted))
  rows <- suppressWarnings(layer$geom$handle_na(painted, params))
  if (point) {
    if (!is.null(painted$.observed_x)) {
      # A row lacking one coordinate can still train the opposite scale.
      need(identical(rows$.source_row, which(complete.cases(painted[c("x","y")]))), "r_missing_values")
      rows <- painted
    }
    rows$shape <- point_shapes(rows$shape)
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
trace_guide <- function(layer, item, scale, guides, reserve) {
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
  if (layer$point) reserve(length(ids))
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
  if (layer$point) layer <- point_blocks(layer, reserve)
  layer
}

trace_ink <- function(colours, alpha) {
  need(!inherits(colours, "GridPattern") && !is.list(colours), "r_gradient_fill")
  # Hiding a point leaves its edge and face colours independently editable.
  hidden <- !is.na(alpha) & alpha == 0
  alpha[hidden] <- NA_real_
  rgba <- grDevices::col2rgb(scales::alpha(colours, alpha), alpha = TRUE)
  opacity <- rgba[4L, ] / 255
  opacity[hidden] <- 0
  list(rgb = sprintf("#%02X%02X%02X", rgba[1L, ], rgba[2L, ], rgba[3L, ]),
       alpha = opacity, ink = rgba[4L, ] > 0)
}

# Resolve aliases before counting runs. Shapes without a fill ignore fill
# mappings, and a symbol with no outline gets its colour from the face.
point_styles <- function(data) {
  shape <- point_shapes(data$shape)
  edge <- trace_ink(data$colour, data$alpha)
  fill <- trace_ink(data$fill, data$alpha)
  outlined <- shape >= 21L & data$stroke > 0 & edge$ink
  face <- shape >= 21L & !outlined
  data.frame(shape = shape, size = data$size, stroke = data$stroke, face = face,
             colour = ifelse(face, fill$rgb, edge$rgb),
             alpha = ifelse(face, fill$alpha, edge$alpha),
             fill = ifelse(outlined & fill$ink, fill$rgb, NA_character_),
             fill_alpha = ifelse(outlined, fill$alpha, 0))
}

# A common symbol or colour can follow another series in the chart model.
# Keep runs in source order so a later point can cover an earlier one. Use
# the unedited rows to recover the same runs even after a colour is changed.
point_blocks <- function(layer, reserve) {
  data <- layer$original
  level <- layer$data$.level
  groups <- layer$guide$groups
  blocks <- list()
  paint <- point_styles(data[layer$data$.source_row, , drop = FALSE])
  for (i in seq_along(groups)) {
    group <- groups[[i]]
    ix <- which(level == i)
    styles <- paint[ix, , drop = FALSE]
    changed <- lapply(styles, function(col) diff(match(col, unique(col))) != 0L)
    start <- Reduce(`|`, changed)
    if (!any(start)) {
      blocks[[length(blocks)+1L]] <- group
      layer$data$.level[ix] <- length(blocks)
      next
    }
    need(is.null(group$key), "r_point_legend_style")
    reserve(sum(start))
    same <- !vapply(changed, any, TRUE)
    outlined <- styles$shape >= 21L & !styles$face
    shared_ink <- same["face"] && !(any(styles$shape %in% 19:20) && any(outlined))
    links <- c(if (same["shape"]) "marker",
               if (all(same[c("size", "stroke")])) "markersize",
               if (same["colour"] && shared_ink) "color",
               if (all(outlined) && same["fill"] && same["fill_alpha"]) "markerfacecolor",
               if (same["alpha"]) "alpha")
    head <- length(blocks) + 1L
    for (run in split(ix, cumsum(c(TRUE, start)))) {
      rows <- layer$data$.source_row[run]
      blocks[[length(blocks)+1L]] <- list(groups = as.list(sort(unique(data$group[rows]))),
          key = NULL, rows = as.list(rows), head = head, links = as.list(links))
      layer$data$.level[run] <- length(blocks)
    }
  }
  layer$guide$groups <- blocks
  layer
}

trace_marks <- function(layer) {
  rows <- layer$data
  edge <- trace_ink(rows$colour, rows$alpha)
  if (layer$point) fill <- trace_ink(rows$fill, rows$alpha)
  lapply(seq_len(nrow(rows)), function(i) {
    common <- list(level = rows$.level[i],
                   x = if (is.finite(rows$x[i])) rows$x[i],
                   y = if (is.finite(rows$y[i])) rows$y[i],
                   colour = edge$rgb[i], alpha = edge$alpha[i])
    if (!is.null(layer$observed)) {
      common$observed <- list(x = if (is.finite(layer$observed$x[i])) layer$observed$x[i],
                              y = if (is.finite(layer$observed$y[i])) layer$observed$y[i],
                              swapped = layer$swapped)
    }
    style <- if (layer$point) {
      symbol <- list(shape = as.integer(rows$shape[i]), size = as.numeric(rows$size[i]),
                     stroke = as.numeric(rows$stroke[i]), fill = fill$rgb[i], fill_alpha = fill$alpha[i])
      if (symbol$shape >= 21L && isTRUE(rows$alpha[i] == 0)) {
        symbol$edge_ink <- edge$ink[i]
        symbol$fill_ink <- fill$ink[i]
      }
      symbol
    } else {
      list(linewidth = stroke(as.numeric(rows$linewidth[i])), linetype = as.character(rows$linetype[i]))
    }
    c(common, style)
  })
}

line_readers <- function() {
  kinds <- c("category", "linear", "date", "log", "reverse")
  # A run is a selectable artist. Account for the whole plot before allocating
  # per-run row lists, including runs in later point layers.
  limit <- 256L
  count <- 0L
  reserve <- function(n) {
    count <<- count + n
    need(count <= limit, "r_point_style_limit", limit = limit)
  }
  reader <- function(name, geom) list(
    name = name, geoms = geom, x = kinds, y = kinds, flip = geom == "GeomPoint",
    check = function(item) need(!inherits(item$position, c("PositionJitter", "PositionJitterdodge")),
                                "r_geometry_unrecognised"),
    check_data = function(data) need(nrow(data) > 0L, "r_missing_values"),
    read = read_trace, guide = function(...) trace_guide(..., reserve = reserve), fields = trace_marks,
    scale = function(g) list(groups = g$groups, cap = g$cap, join = g$join),
    locate = function(layer, axes) {
      if (!is.null(layer$data$.observed_x)) {
        raw <- layer$data[c(".observed_x",".observed_y")]
        if (layer$swapped) raw <- rev(raw)
        layer$observed <- list(x = axis_values(raw[[1L]], axes$x$kind), y = axis_values(raw[[2L]], axes$y$kind))
      }
      for (d in c("x", "y")) {
        kind <- axes[[d]]$kind
        values <- axis_values(layer$data[[d]], kind)
        # CoordCartesian pins infinities to the panel edge. Substituting that
        # edge as a data value would move the point when the range changes.
        invalid <- is.infinite(values) | (kind == "log" & values <= 0)
        need(!any(invalid, na.rm = TRUE), "r_nonfinite_coordinate", axis = d)
        layer$data[[d]] <- values
      }
      layer
    }
  )
  list(reader("steps", "GeomStep"), reader("lines", "GeomLine"),
       reader("paths", "GeomPath"), reader("points", "GeomPoint"))
}
