# GeomSmooth uses a ribbon with an unpainted edge, then an independent path.
# The other ribbon geoms can stroke either edge, both, or the entire contour.
# Keep ggplot2's fitted values, stat_align padding and post-position baselines.
read_bands <- function(original, painted, layer, layout) {
  params <- layer$computed_geom_params
  flipped <- isTRUE(params$flipped_aes)
  smooth <- inherits(layer$geom, "GeomSmooth")
  painted$.source_row <- seq_len(nrow(painted))
  hidden <- attr(painted, "tavotto_band")
  if (!is.null(hidden)) {
    painted$alpha <- hidden$alpha
    painted$colour <- hidden$colour
  }
  painted$.brush <- hidden$brush %||% TRUE
  painted$.pen <- hidden$pen %||% TRUE
  data <- suppressWarnings(layer$geom$handle_na(painted, params))
  data <- ggplot2::flip_data(data, flipped)
  has_band <- !smooth || (isTRUE(params$se) && all(c("ymin", "ymax") %in% names(data)))
  need(nrow(data) > 0L, "r_missing_values")
  list(original = original, data = data, point = FALSE, cap = params$lineend %||% "butt",
       join = params$linejoin %||% "round", horizontal = xor(flipped, inherits(layout$coord, "CoordFlip")),
       outline = if (has_band) params$outline.type %||% "both", smooth = smooth)
}

locate_bands <- function(layer, axes) {
  dims <- if (layer$horizontal) c("y", "x") else c("x", "y")
  for (key in c("x", if (layer$smooth) "y", if (!is.null(layer$outline)) c("ymin", "ymax"))) {
    dim <- dims[if (key == "x") 1L else 2L]
    values <- axis_values(layer$data[[key]], axes[[dim]]$kind)
    need(all(is.finite(values)), "r_nonfinite_coordinate", axis = dim)
    layer$data[[key]] <- values
  }
  layer
}

# The device writes opacity with two significant digits after quantising the
# ink. Keep a separately edited brush value only when that is what it drew.
# In particular, 1/255 does not round-trip as an explicit 1/255 in the SVG.
brush_opacity <- function(channel, alpha, original) {
  a <- alpha[1L]
  if (is.finite(a) && a > 0 && a < 1 && a == signif(channel, 2L) &&
      all(!is.na(alpha) & alpha == a) && any(is.na(original) | original != a)) a else channel
}

band_fields <- function(layer) {
  # After handle_na a single series can own disjoint runs with different
  # drawn group numbers. Keep the original group for write-back.
  lapply(seq_along(layer$guide$groups), function(level) {
    d <- layer$data[layer$data$.level == level, , drop = FALSE]
    ink <- trace_ink(d$colour, rep(NA_real_, nrow(d)))
    brush <- trace_ink(d$fill, d$alpha)
    # An empty density fill can still carry an alpha for a later colour edit.
    if (all(is.na(d$fill))) brush <- trace_ink(rep("white", nrow(d)), d$alpha)
    need(length(unique(brush$rgb)) == 1L && length(unique(brush$alpha)) == 1L, "r_gradient_fill")
    need(nrow(unique(d[c("colour", "linewidth", "linetype")])) == 1L, "r_line_style")
    ribbon <- !is.null(layer$outline)
    if (ribbon && !anyNA(d$fill) && (layer$outline != "full" || is.na(d$colour[1])))
      brush$alpha[1] <- brush_opacity(brush$alpha[1], d$alpha, layer$original$alpha[d$.source_row])
    fill <- if (ribbon) list(colour = if (is.na(d$fill[1])) "none" else brush$rgb[1],
                             alpha = brush$alpha[1], visible = d$.brush[1])
    key <- layer$guide$groups[[level]]$key
    if (!is.null(key) && !is.null(layer$key_fills) && all(is.na(d$fill))) {
      colour <- hex(layer$key_fills[key])
      if (colour != "none") fill$key_fill <- colour
    }
    list(fill = fill,
      pen = if (!is.na(d$colour[1])) list(colour = ink$rgb[1], alpha = ink$alpha[1],
        linewidth = stroke(d$linewidth[1]), linetype = as.character(d$linetype[1]), visible = d$.pen[1]),
      runs = unname(lapply(split(d, factor(d$group)), function(run) {
        list(x = as.list(run$x), y = if (layer$smooth) as.list(run$y),
             lower = if (ribbon) as.list(run$ymin), upper = if (ribbon) as.list(run$ymax),
             padding = as.list(which(run$align_padding %||% FALSE)))
      })))
  })
}

band_reader <- function(reader) {
  band <- reader("bands", c("GeomSmooth", "GeomRibbon", "GeomArea", "GeomDensity"))
  band$flip <- TRUE
  band$project <- read_bands
  band$locate <- locate_bands
  band$fields <- band_fields
  band$guide <- function(layer, item, scale, guides) {
    layer <- trace_guide(layer, item, scale, guides, reserve = NULL)
    # A density layer can map only its outline while a merged guide also
    # supplies a fill. Match the trained key by level, not by panel colour.
    if (inherits(item$geom, "GeomDensity") && length(layer$guide$levels) &&
        is.null(item$aes_params$fill) && !"fill" %in% layer$guide$mapped) {
      merged <- Filter(function(g) all(c(layer$guide$aesthetic, "fill") %in% g$aesthetic), guides)
      if (length(merged) == 1L) {
        key <- merged[[1L]]$key
        need(identical(as.character(key$.value), layer$guide$levels), "r_legend_unrecognised")
        layer$key_fills <- key$fill
      }
    }
    for (name in c("horizontal", "outline", "smooth")) layer$guide[[name]] <- layer[[name]]
    layer
  }
  band$scale <- function(g) list(groups = g$groups, horizontal = g$horizontal, outline = g$outline,
                                 smooth = g$smooth, cap = g$cap, join = g$join)
  band
}
