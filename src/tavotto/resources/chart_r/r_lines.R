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

# Match each trained guide against the unedited scale. A partial or reversed
# guide changes the sample list, never the order or membership of the series.
trace_guide <- function(layer, item, scale, guides, reserve) {
  data <- layer$original
  mapped <- intersect(setdiff(names(item$computed_mapping), names(item$aes_params)),
                      c("colour", "linetype", "linewidth", "shape", "size", "fill", "alpha"))
  discrete <- Filter(function(n) {
    s <- scale(n)
    !is.null(s) && s$is_discrete()
  }, mapped)
  visible <- if (isFALSE(item$show.legend)) integer() else
    which(vapply(guides, function(g) length(intersect(g$aesthetic, mapped)) > 0L, TRUE))
  guide <- list(aesthetic = "", mapped = mapped, levels = character())
  identities <- lapply(discrete, function(n) {
    s <- scale(n)
    match(data[[n]], s$map(s$get_limits()))
  })
  groups <- data$group
  if (layer$point && !"group" %in% names(item$computed_mapping)) {
    if (length(discrete)) {
      # A categorical x contributes to ggplot's group number, not its colour.
      membership <- do.call(paste, identities)
      groups <- match(membership, unique(membership[do.call(order, identities)]))
    } else groups[] <- 1L
  }
  drawn <- groups[layer$data$.source_row]
  need(!anyNA(drawn), "r_legend_subset")
  ids <- sort(unique(drawn))
  if (layer$point) reserve(length(ids))
  layer$data$.level <- match(drawn, ids)
  rows <- lapply(ids, function(id) which(groups == id))
  guide$groups <- lapply(rows, function(ix) list(groups = as.list(sort(unique(data$group[ix]))), key = NULL))
  membership <- unlist(lapply(guide$groups, function(g) g$groups))
  need(!anyDuplicated(membership), "r_legend_unrecognised")
  fields <- c(colour="color", shape="marker", linetype="linestyle", size="markersize",
              alpha="alpha", linewidth="linewidth", fill="markerfacecolor")
  if (length(discrete) > 1L) {
    # A colour belongs to the whole group, even when another mapped variable
    # splits it into different shapes. Each property follows its own first series.
    for (i in seq_along(discrete)) {
      values <- vapply(rows, function(ix) identities[[i]][ix[1L]], 0L)
      heads <- match(values, values)
      for (j in seq_along(ids)) guide$groups[[j]]$heads[[fields[[discrete[i]]]]] <- heads[j]
    }
  }

  for (index in visible) {
    spec <- guides[[index]]
    paints <- intersect(spec$aesthetic, mapped)
    need(all(paints %in% discrete), "r_multiple_legends")
    levels <- as.character(spec$key$.value)
    if (index == visible[1L]) {
      guide$aesthetic <- paints[1L]
      guide$scale <- scale(guide$aesthetic)
      guide$levels <- levels
    }
    key <- rep(NA_integer_, nrow(data))
    for (i in seq_along(levels)) {
      hit <- rep(TRUE, nrow(data))
      for (name in paints) hit <- hit & data[[name]] %in% spec$key[[name]][i]
      need(!any(hit & !is.na(key)), "r_legend_colours_repeated")
      key[hit] <- i
    }
    need(setequal(na.omit(key[layer$data$.source_row]), seq_along(levels)), "r_legend_subset")
    keys <- vapply(rows, function(ix) {
      k <- unique(na.omit(key[ix]))
      need(length(k) <= 1L, "r_legend_unrecognised")
      if (length(k)) k[[1L]] else NA_integer_
    }, 0L)
    independent <- length(visible) > 1L || anyDuplicated(na.omit(keys)) > 0L ||
      length(setdiff(discrete, paints)) > 0L
    fixed <- intersect(names(spec$override.aes), c(names(fields), "stroke"))
    if (!is.null(layer$boxes)) {
      # Each distribution uses its own whole-region key. Several positions
      # can share a level and a separate point layer can share its guide.
      need(length(visible) == 1L && !length(fixed), "r_legend_unrecognised")
      for (j in which(!is.na(keys))) guide$groups[[j]]$key <- keys[j]
      next
    }
    if (length(fixed) || independent) {
      need(length(spec$decor) == 1L, "r_legend_unrecognised")
      d <- spec$decor[[1L]]$data
      d$x <- d$y <- 0
      d$.level <- d$.id
      if (layer$point) d$shape <- point_shapes(d$shape)
      glyphs <- trace_marks(list(data = d, point = layer$point))
      # An explicit override only detaches that channel. A point's shape
      # also controls whether the pen and face are drawn.
      if ("shape" %in% fixed) fixed <- c(fixed, "linewidth", "fill")
      if ("stroke" %in% fixed) fixed <- c(fixed, "linewidth", "size")
      follow <- if (independent) paints else names(fields)
      follow <- setdiff(follow, fixed)
    }
    for (j in which(!is.na(keys))) {
      i <- keys[j]
      if (index == visible[1L]) guide$groups[[j]]$key <- i
      if (!length(fixed) && !independent) next
      entry <- list(mapping = index, level = levels[i], key = i, fields = as.list(unname(fields[follow])),
                    glyph = if (j == match(i, keys)) glyphs[[i]])
      guide$groups[[j]]$samples <- c(guide$groups[[j]]$samples, list(entry))
    }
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
       reader("paths", "GeomPath"), reader("points", "GeomPoint"),
       segment_reader(reader), band_reader(reader))
}
