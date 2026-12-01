ggplot_bordered_point_markers <- c("o" = 21L, "s" = 22L, "D" = 23L, "^" = 24L, "v" = 25L)

ggplot_point_markers <- function(pch) {
  if (length(pch) && all(pch %in% ggplot_bordered_point_markers)) {
    # Keep painted markers in the family with independent fill and stroke.
    return(ggplot_bordered_point_markers)
  }
  c("o" = 19L, "s" = 15L, "^" = 17L, "D" = 18L)
}

ggplot_point_aesthetic_size <- function(area) sqrt(area) / ggplot2::.pt

ggplot_point_aesthetic_stroke <- function(width) width / ggplot_lwd_pt * 2 / ggplot2::.stroke

ggplot_point_marker <- function(pch) {
  if (length(pch) != 1L || !is.numeric(pch) || !is.finite(pch)) return(NULL)
  if (pch == 16L) pch <- 19L
  markers <- ggplot_point_markers(pch)
  at <- match(pch, markers)
  if (!is.na(at)) names(markers)[[at]]
}

ggplot_point_paint_channels <- function(pch) {
  if (length(pch) && all(pch %in% ggplot_bordered_point_markers)) {
    return(c(facecolor = "fill", edgecolor = "col"))
  }
  if (length(pch) && all(pch %in% 15:20)) return(c(facecolor = "col"))
  character()
}

ggplot_style_point_key <- function(params, key, patch) {
  data <- params$decor$geom_point$data
  if (!is.null(patch$marker) && patch$marker != "original") {
    shape <- ggplot_point_markers(data$shape[[key]])[[patch$marker]]
    if ("shape" %in% names(params$key)) params$key$shape[[key]] <- shape
    data$shape[[key]] <- shape
  }
  for (prop in intersect(names(patch), c("facecolor", "edgecolor"))) {
    channel <- ggplot_point_paint_channels(data$shape[[key]])[[prop]]
    field <- if (channel == "fill") "fill" else "colour"
    original <- ggplot_uniform_pigment(data[[field]][[key]])
    data[[field]][[key]] <- ggplot_edit_pigment(patch[[prop]], original, patch$alpha, data$alpha[[key]])
  }
  if (!is.null(patch$size)) data$size[[key]] <- ggplot_point_aesthetic_size(patch$size)
  if (!is.null(patch$linewidth)) {
    data$stroke[[key]] <- ggplot_point_aesthetic_stroke(patch$linewidth)
  }
  if (!is.null(patch$alpha)) data$alpha[[key]] <- patch$alpha
  params$decor$geom_point$data <- data
  params
}

ggplot_style_point_grob <- function(points, count, rows, values, edit, original_alpha) {
  patch <- function(current, value) {
    if (is.null(rows)) return(value)
    current <- rep_len(current, count)
    current[rows] <- value
    current
  }
  select <- function(value) if (is.null(rows)) value else rep_len(value, count)[rows]
  if (!is.null(edit$size) || !is.null(edit$linewidth)) {
    stroke <- select(points$gp$lwd)
    size <- select(points$gp$fontsize) - stroke
    if (!is.null(edit$size)) size <- sqrt(values$size)
    if (!is.null(edit$linewidth)) {
      stroke <- values$linewidth / ggplot_lwd_pt
      points$gp$lwd <- patch(points$gp$lwd, stroke)
    }
    points$gp$fontsize <- patch(points$gp$fontsize, size + stroke)
  }
  shape <- select(points$pch)
  channels <- ggplot_point_paint_channels(unique(shape))
  for (prop in intersect(names(edit), names(channels))) {
    channel <- channels[[prop]]
    value <- points$gp[[channel]]
    original <- ggplot_uniform_pigment(select(value))
    pigment <- ggplot_edit_pigment(values[[prop]], original, edit$alpha, original_alpha)
    points$gp[[channel]] <- patch(value, pigment)
  }
  if (!is.null(edit$marker) && values$marker != "original") {
    points$pch <- patch(points$pch, ggplot_point_markers(shape)[[values$marker]])
  }
  if (!is.null(edit$alpha)) {
    fields <- if (length(channels)) unname(channels) else c("col", "fill")
    for (field in fields) {
      pigment <- points$gp[[field]]
      if (!length(pigment)) next
      points$gp[[field]] <- patch(pigment, scales::alpha(select(pigment), values$alpha))
    }
  }
  points
}

ggplot_apply_point_styles <- function(points, rows, layout, panel, values, local = FALSE) {
  projected <- layout$coord$transform(rows[c("x", "y")], layout$panel_params[[panel]])
  count <- nrow(rows)
  if (!inherits(points, "points") || length(points$x) != count || length(points$y) != count ||
      !isTRUE(all.equal(as.numeric(points$x), as.numeric(projected$x), tolerance = 1e-12)) ||
      !isTRUE(all.equal(as.numeric(points$y), as.numeric(projected$y), tolerance = 1e-12))) {
    stop("Tavotto could not match the R point geometry.")
  }
  shared <- points$tavotto_point_shared
  if (local) {
    shared <- shared %||% points
  } else if (!is.null(shared)) {
    shared <- ggplot_record_point_styles(shared, rows, values)
  }
  result <- ggplot_record_point_styles(points, rows, values)
  result$tavotto_point_shared <- shared
  result
}

ggplot_record_point_styles <- function(points, rows, values) {
  count <- nrow(rows)
  base <- points$tavotto_point_base %||% points
  alpha <- points$tavotto_point_alpha %||% rep_len(rows$alpha, count)
  edits <- as.data.frame(values)
  combinations <- unique(edits)
  for (index in seq_len(nrow(combinations))) {
    combination <- combinations[index, , drop = FALSE]
    patch <- Filter(function(value) !is.na(value), as.list(combination))
    if (!length(patch)) next
    same <- Map(function(column, value) {
      if (is.na(value)) is.na(column) else !is.na(column) & column == value
    }, edits, combination)
    selected <- which(Reduce(`&`, same))
    original <- unique(alpha[selected])
    original <- if (length(original) == 1L && is.finite(original)) original
    points <- ggplot_style_point_grob(points, count, selected, patch, patch, original)
    if (!is.null(patch$alpha)) alpha[selected] <- patch$alpha
  }
  points$tavotto_point_base <- base
  points$tavotto_point_alpha <- alpha
  points
}

ggplot_point_guide_recipe <- function(aesthetics, recipes) {
  list(key = "geom_point", aesthetics = aesthetics, recipes = recipes, apply = ggplot_style_point_key)
}

ggplot_pointrange_center_paint <- function(grob, values, alpha) {
  center <- ggplot_pointrange_parts(grob)[[2L]]
  if (is.null(center)) stop("Tavotto could not match the R point range center.")
  count <- length(center$x)
  center <- ggplot_style_point_grob(center, count, NULL, values, values, alpha)
  if (!is.null(values$alpha)) center$tavotto_point_alpha <- values$alpha
  grob$children[[2L]] <- center
  grob
}

ggplot_apply_pointrange_center_paint <- function(grob, rows, layout, panel, values) {
  center <- ggplot_pointrange_parts(grob)[[2L]]
  projected <- layout$coord$transform(rows[c("x", "y")], layout$panel_params[[panel]])
  if (is.null(center) || length(center$x) != nrow(rows) ||
      !isTRUE(all.equal(as.numeric(center$x), as.numeric(projected$x), tolerance = 1e-12)) ||
      !isTRUE(all.equal(as.numeric(center$y), as.numeric(projected$y), tolerance = 1e-12))) {
    stop("Tavotto could not match the R point range center.")
  }
  alpha <- unique(center$tavotto_point_alpha %||% rows$alpha)
  if (length(alpha) != 1L || !is.finite(alpha)) alpha <- NULL
  ggplot_pointrange_center_paint(grob, values, alpha)
}

# Translate fixed point-series styles to the captured grid grob. A mapped
# aesthetic belongs to the data scale, even if its current values coincide.
ggplot_point_fields <- function(points, data, mapped) {
  if (!inherits(points, "points") || !is.null(points$vp) || !nrow(data) ||
      length(points$x) != nrow(data) || length(points$y) != nrow(data) ||
      !all(grid::unitType(points$x) == "native") || !all(grid::unitType(points$y) == "native") ||
      !all(is.finite(c(as.numeric(points$x), as.numeric(points$y))))) return(list())
  ggplot_point_style_fields(points, points$tavotto_point_alpha %||% data$alpha, mapped, seq_len(nrow(data)))
}

ggplot_point_style_fields <- function(points, alpha, mapped, indices) {
  select <- function(values) {
    if (length(values) <= 1L) values else values[(indices - 1L) %% length(values) + 1L]
  }
  base_size <- unique(round(select(points$gp$fontsize) - select(points$gp$lwd), 9))
  shape <- unique(select(points$pch))
  marker <- ggplot_point_marker(shape)
  channels <- ggplot_point_paint_channels(shape)
  paint <- list()
  for (prop in names(channels)) {
    channel <- channels[[prop]]
    aesthetic <- if (channel == "fill") "fill" else "colour"
    if (!aesthetic %in% mapped) {
      pigment <- ggplot_uniform_pigment(select(points$gp[[channel]]))
      paint[[prop]] <- pigment$rgb
    }
  }
  stroke <- unique(select(points$gp$lwd)) * ggplot_lwd_pt
  if ("edgecolor" %in% names(channels) && !"stroke" %in% mapped &&
      length(stroke) == 1L && is.finite(stroke) && stroke >= 0) paint$linewidth <- stroke
  alpha <- unique(select(alpha))
  used <- if (length(channels)) unname(channels) else c("col", "fill")
  pigments <- lapply(used, function(channel) select(points$gp[[channel]]))
  if (!all(vapply(pigments, function(values) {
    is.null(values) || is.character(values) || (is.logical(values) && all(is.na(values)))
  }, logical(1L)))) {
    alpha <- NULL
  } else if (length(alpha) == 1L && is.na(alpha)) {
    # Inherit the opacity of the pigments actually drawn in this series.
    pigments <- unique(unlist(pigments, use.names = FALSE))
    pigments <- pigments[!is.na(pigments)]
    if (length(pigments)) alpha <- unique(grDevices::col2rgb(pigments, alpha = TRUE)[4L, ]) / 255
  }
  c(Filter(Negate(is.null), list(
    size = if (!"size" %in% mapped && is_positive_ggplot_number(base_size)) base_size^2,
    marker = if (!"shape" %in% mapped) marker,
    alpha = if (!"alpha" %in% mapped && is.numeric(alpha) && length(alpha) == 1L &&
                is.finite(alpha) && alpha >= 0 && alpha <= 1) alpha
  )), paint)
}
