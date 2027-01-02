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
         as.character(d$linetype[1L]) %in% c("1", "solid"), "r_line_style")
    style <- distribution_ink(d)
    if (isFALSE(d$.tavotto_visible[1L])) style$visible <- FALSE
    if (!layer$boxes) {
      left <- d$x - d$violinwidth * (d$x - d$xmin)
      right <- d$x + d$violinwidth * (d$xmax - d$x)
      up <- order(d$y)
      down <- order(d$y, decreasing = TRUE)
      return(c(style, list(x = as.list(c(left[up], right[down])), y = as.list(along(d$y[c(up, down)])))))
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
    c(style, list(x = as.list(d$x),
                  y = as.list(along(c(d$ymin, d$lower, d$middle, d$upper, d$ymax))),
                  width = width, cap = width * (params$staplewidth %||% 0),
                  ratio = params$fatten %||% 2, dots = dots))
  })
}

distribution_reader <- list(
  name = "distributions", geoms = c("GeomBoxplot", "GeomViolin"), flip = TRUE,
  x = c("category","linear","date","log"), y = c("category","linear","date","log"),
  check = function(item) need(!inherits(item$position, c("PositionJitter","PositionJitterdodge")),
                              "r_geometry_unrecognised"),
  check_data = function(d) need(nrow(d) > 0L, "r_missing_values"),
  read = read_distribution,
  guide = function(...) {
    layer <- trace_guide(..., reserve = NULL)
    q <- layer$params$quantile_gp$linetype
    layer$guide$quantiles <- length(q) > 0L && any(!q %in% c(0,"blank"))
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
  scale = function(g) g[c("groups","horizontal","notch","quantiles","key_horizontal","styles")],
  locate = function(layer, axes) {
    need(axes[[if (layer$horizontal) "y" else "x"]]$kind != "log", "r_coordinates")
    layer$along <- axes[[if (layer$horizontal) "x" else "y"]]$kind
    layer
  },
  fields = distribution_fields
)
