# Retain the post-stat, post-position geometry. In particular the width can
# differ between boxes, and a violin need not be symmetric about its centre.
read_distribution <- function(original, painted, scale, item) {
  params <- item$computed_geom_params
  horizontal <- isTRUE(painted$flipped_aes[1L])
  data <- ggplot2::flip_data(painted, horizontal)
  data$.source_row <- seq_len(nrow(data))
  list(original = original, data = data, point = FALSE, horizontal = horizontal,
       boxes = inherits(item$geom, "GeomBoxplot"), params = params)
}

violin_strokes <- function(data, order, pen) {
  if (is.null(data$quantile) || all(pen$linetype %in% c(0, "blank"))) return(NULL)
  # GeomViolin first closes the whole outline and only then selects rows
  # carrying a quantile. A minimum can therefore be drawn there and back.
  prob <- data$quantile[order]
  at <- c(seq_along(order), 1L)
  at <- at[!is.na(prob[at])]
  if (!length(at)) return(NULL)
  need(all(lengths(pen) <= 1L), "r_violin_quantiles")
  q <- prob[at]
  paths <- lapply(unique(q), function(p) as.list(at[q == p] - 1L))
  stroke_ink <- trace_ink(pen$colour %||% data$colour[1L], data$alpha[1L])
  list(paths = paths, colour = stroke_ink$rgb, alpha = stroke_ink$alpha,
       linked = is.null(pen$colour), linetype = as.character(pen$linetype),
       linewidth = if (!is.null(pen$linewidth)) stroke(pen$linewidth))
}

distribution_ink <- function(d) {
  edge <- trace_ink(d$colour[1L], NA_real_)
  # An empty brush has no visible ink, but its alpha still governs a new fill.
  empty <- is.na(d$fill[1L])
  fill <- trace_ink(if (empty) "white" else d$fill[1L], d$alpha[1L])
  need(edge$alpha == 1, "r_line_style")
  list(colour = edge$rgb, fill = if (empty) "none" else fill$rgb,
       opacity = fill$alpha, linewidth = stroke(d$linewidth[1L]),
       linetype = as.character(d$linetype[1L]))
}

distribution_fields <- function(layer) {
  params <- layer$params
  along <- function(v) axis_values(v, layer$along)
  lapply(seq_along(layer$guide$groups), function(i) {
    d <- layer$data[layer$data$.level == i, , drop = FALSE]
    need(nrow(unique(d[c("fill", "alpha", "colour", "linewidth", "linetype")])) == 1L &&
         (layer$boxes || as.character(d$linetype[1L]) %in% c("1", "solid")), "r_line_style")
    style <- distribution_ink(d)
    if (isFALSE(d$.tavotto_visible[1L])) style$visible <- FALSE
    if (!layer$boxes) {
      left <- d$x - d$violinwidth * (d$x - d$xmin)
      right <- d$x + d$violinwidth * (d$xmax - d$x)
      up <- order(d$y)
      down <- order(d$y, decreasing = TRUE)
      return(c(style, list(x = as.list(axis_values(c(left[up], right[down]), layer$across)),
                           y = as.list(along(d$y[c(up, down)])),
                           interior = violin_strokes(d, c(up, down), params$quantile_gp))))
    }
    need(nrow(d) == 1L, "r_geometry_unrecognised")
    for (gp in list(params$box_gp, params$whisker_gp, params$median_gp, params$staple_gp))
      need(all(vapply(gp, is.null, TRUE)), "r_line_style")
    g <- params$outlier_gp
    symbol <- g$shape %||% d$shape %||% 19
    values <- d$outliers[[1L]]
    dots <- NULL
    if (length(values) && !is.na(symbol) && !isFALSE(params$outliers)) {
      need(symbol %in% 15:20, "r_shape_unrecognised")
      ink <- trace_ink(g$colour %||% d$colour, g$alpha %||% d$alpha)
      dots <- list(values = as.list(along(values)), shape = symbol,
                   size = g$size %||% d$size %||% 1.5, stroke = g$stroke %||% 0.5,
                   colour = ink$rgb, alpha = ink$alpha, linked = is.null(g$colour))
    }
    width <- d$xmax - d$xmin
    # The statistic is trained in transformed space. Name the five values
    # from low to high in data units, without sorting the outlier paint order.
    bounds <- along(c(d$ymin, d$lower, d$middle, d$upper, d$ymax))
    if (layer$along == "reverse") bounds <- rev(bounds)
    c(style, list(x = as.list(axis_values(d$x, layer$across)), y = as.list(bounds),
                  width = width, cap = width * (params$staplewidth %||% 0),
                  ratio = params$fatten %||% 2, dots = dots))
  })
}

distribution_reader <- list(
  name = "distributions", geoms = c("GeomBoxplot", "GeomViolin"), flip = TRUE,
  x = c("category","linear","date","log","reverse"),
  y = c("category","linear","date","log","reverse"),
  check = function(item) need(!inherits(item$position, c("PositionJitter","PositionJitterdodge")),
                              "r_geometry_unrecognised"),
  check_data = function(d) need(nrow(d) > 0L, "r_missing_values"),
  read = read_distribution,
  guide = function(...) {
    layer <- trace_guide(..., reserve = NULL)
    layer$guide$notch <- isTRUE(layer$params$notch)
    layer$guide$horizontal <- layer$horizontal
    # CoordFlip changes the panel only. The sample keeps the geom's orientation.
    layer$guide$key_horizontal <- isTRUE(layer$params$flipped_aes)
    layer$guide$styles <- lapply(seq_along(layer$guide$levels), function(i) {
      members <- Filter(function(g) isTRUE(g$key == i), layer$guide$groups)
      ids <- unlist(lapply(members, function(g) g$groups))
      original <- layer$original[layer$original$group %in% ids, , drop = FALSE]
      need(nrow(original) > 0L, "r_legend_subset")
      distribution_ink(original)
    })
    layer
  },
  scale = function(g) g[c("groups","horizontal","notch","key_horizontal","styles")],
  locate = function(layer, axes) {
    layer$across <- axes[[if (layer$horizontal) "y" else "x"]]$kind
    layer$along <- axes[[if (layer$horizontal) "x" else "y"]]$kind
    need(layer$across != "log", "r_coordinates")
    layer
  },
  fields = distribution_fields
)
