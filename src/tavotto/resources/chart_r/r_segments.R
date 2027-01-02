# Ask the actual geom for its ends, before coord transforms them into panel
# fractions. These coordinates only verify the opening drawing. Reference
# series retain their position or equation, never a snapshot of the limits.
segment_heads <- function(params, data) {
  a <- params[["arrow"]]
  if (is.null(a)) return(NULL)
  valid <- function(x) is.numeric(x) && length(x) == 1L && is.finite(x)
  need(inherits(a, "arrow") && valid(a$angle) && a$angle > 0 && a$angle < 90 &&
       length(a$length) == 1L && grid::unitType(a$length) %in%
         c("inches", "cm", "mm", "points", "bigpts", "picas", "dida", "cicero", "scaledpts") &&
       valid(a$type) && a$type %in% 1:2 && valid(a$ends) && a$ends %in% 1:3, "r_line_style")
  size <- 72 * grid::convertWidth(a$length, "inches", valueOnly = TRUE)
  need(valid(size) && size > 0, "r_line_style")
  angle <- a$angle * pi / 180
  head <- list(ends = c("first", "last", "both")[a$ends], type = c("open", "closed")[a$type],
               head_pt = c(2 * size * sin(angle), size * cos(angle)))
  if (head$type == "closed") {
    # A closed broken triangle is not a box. Keep it outside the closure gate.
    need(all(as.character(data$linetype) %in% c("1", "solid")), "r_line_style")
    if (!is.null(params$arrow.fill)) {
      need(length(params$arrow.fill) == 1L, "r_line_style")
      fill <- trace_ink(params$arrow.fill, NA_real_)
      need(fill$alpha %in% c(0, 1), "r_line_style")
      head$fill <- if (fill$alpha == 0) "none" else fill$rgb
    }
  }
  head
}

read_segments <- function(original, painted, layer, layout) {
  params <- layer$computed_geom_params
  reference <- switch(class(layer$geom)[1L], GeomHline = "y", GeomVline = "x", GeomAbline = "slope")
  if (!is.null(reference)) need(is.null(params$arrow), "r_line_style")
  flipped <- inherits(layout$coord, "CoordFlip")
  if (identical(reference, "slope"))
    need(!flipped && identical(layout$coord$clip, "on"), "r_coordinates")
  if (is.null(reference)) painted$.source_row <- seq_len(nrow(painted))
  drawn <- NULL
  coord <- ggplot2::ggproto(NULL, layout$coord, transform = function(data, panel_params) {
    drawn <<- data
    data
  })
  rows <- suppressWarnings(layer$geom$handle_na(painted, params))
  suppressWarnings(layer$geom$draw_panel(rows, layout$panel_params[[1L]], coord))
  need(!is.null(drawn) && nrow(drawn) > 0L, "r_missing_values")
  members <- NULL
  if (!is.null(reference)) {
    # The reference geoms call unique() *after* assigning their endpoints.
    # A single drawn rule can therefore own several original rows.
    fields <- setdiff(names(painted), c("x", "y", "xend", "yend"))
    members <- split(seq_len(nrow(painted)), vctrs::vec_match(painted[fields], drawn[fields]))
    need(length(members) == nrow(drawn), "r_missing_values")
    drawn$.source_row <- vapply(members, `[[`, 1L, 1L)
    if (flipped) reference <- if (reference == "x") "y" else "x"
  }
  if (flipped) drawn <- ggplot2::flip_data(drawn, TRUE)
  list(original = original, data = drawn, point = FALSE, cap = params$lineend %||% "butt",
       heads = segment_heads(params, drawn),
       join = params$linejoin %||% "round", reference = reference, members = members)
}

segment_guide <- function(layer, item, scale, guides) {
  layer <- trace_guide(layer, item, scale, guides, reserve = NULL)
  d <- layer$data
  # Keep adjacent segments with the same original pen together; editing two
  # pens to the same colour in a copy must not merge their row locators.
  original <- layer$original[d$.source_row, , drop = FALSE]
  ink <- trace_ink(original$colour, original$alpha)
  styles <- data.frame(level = d$.level, colour = ink$rgb, alpha = ink$alpha,
                       width = original$linewidth, type = original$linetype)
  changed <- Reduce(`|`, lapply(styles, function(x) diff(match(x, unique(x))) != 0))
  separate <- !is.null(layer$reference) || !is.null(layer$heads)
  runs <- if (separate) seq_len(nrow(d)) else cumsum(c(TRUE, changed))
  groups <- layer$guide$groups
  counts <- tabulate(d$.level)
  layer$guide$groups <- unname(lapply(split(seq_len(nrow(d)), runs), function(ix) {
    level <- d$.level[ix[1L]]
    g <- groups[[level]]
    g$heads_on_segment <- layer$heads
    if (!is.null(layer$reference) && isFALSE(d$.tavotto_visible[ix])) g$visible <- FALSE
    if (length(ix) < counts[level]) {
      need(is.null(g$key), "r_line_style")
      g$rows <- as.list(if (is.null(layer$reference)) d$.source_row[ix] else layer$members[[ix]])
    }
    g
  }))
  d$.level <- runs
  # A pen lift between adjacent segments preserves their own alpha coats,
  # caps and dash origins even at shared endpoints.
  out <- d[rep(seq_len(nrow(d)), each = 3L), , drop = FALSE]
  for (axis in c("x", "y")) {
    ends <- d[[paste0(axis, "end")]]
    out[[axis]] <- as.vector(rbind(d[[axis]], ends, NA_real_))
  }
  layer$data <- out[-(3L * which(c(diff(runs), 1L) != 0L)), , drop = FALSE]
  layer
}

segment_reader <- function(reader) {
  line <- reader("segments", c("GeomHline", "GeomVline", "GeomAbline", "GeomSegment"))
  line$flip <- TRUE
  line$project <- read_segments
  line$guide <- segment_guide
  locate <- line$locate
  line$locate <- function(layer, axes) {
    layer <- locate(layer, axes)
    dim <- layer$reference
    if (is.null(dim)) return(layer)
    if (dim == "slope") {
      # GeomAbline interprets coefficients after the scales have transformed
      # the axes. Store the equation in the original data coordinates.
      sign <- function(axis) {
        need(axis$kind %in% c("linear", "reverse"), "r_coordinates")
        if (axis$kind == "reverse") -1 else 1
      }
      layer$data$slope <- layer$data$slope * sign(axes$x) * sign(axes$y)
      layer$data$intercept <- layer$data$intercept * sign(axes$y)
    }
    for (j in seq_along(layer$guide$groups)) {
      i <- 2L * j - 1L
      d <- layer$data
      layer$guide$groups[[j]]$reference <- switch(dim, x = list(x = d$x[i]), y = list(y = d$y[i]),
                                                  slope = list(slope = d$slope[i], intercept = d$intercept[i]))
    }
    layer
  }
  line
}
