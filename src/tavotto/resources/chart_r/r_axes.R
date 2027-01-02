# 单面板的坐标系、类别位置、刻度和轴范围。
check_panel <- function(p, handlers = NULL) {
  need(inherits(p$facet, "FacetNull"), "r_facet")
  flipped <- identical(class(p$coordinates)[1L], "CoordFlip") && length(handlers) > 0L &&
    all(vapply(handlers, function(reader) isTRUE(reader$flip), TRUE))
  need(flipped || identical(class(p$coordinates)[1L], "CoordCartesian"), "r_coordinates")
}

axis_kind <- function(scale) {
  if (scale$is_discrete()) return("category")
  name <- scale$get_transformation()$name
  if (!is.character(name) || length(name) != 1L || is.na(name)) return("other")
  if (identical(name, "identity")) return("linear")
  if (identical(name, "log-10")) return("log")
  if (identical(name, "reverse")) return("reverse")
  if (name %in% c("date", "time")) return("date")
  "other"
}

axis_scales <- function(built, handlers) {
  sx <- built$layout$panel_scales_x[[1L]]
  sy <- built$layout$panel_scales_y[[1L]]
  # CoordFlip exchanges the panel parameters but not panel_scales_x/y.
  if (inherits(built$layout$coord, "CoordFlip")) {
    swap <- sx
    sx <- sy
    sy <- swap
  }
  x <- axis_kind(sx)
  y <- axis_kind(sy)
  need(all(vapply(handlers, function(reader) x %in% reader$x, TRUE)), "r_x_not_categorical")
  need(all(vapply(handlers, function(reader) y %in% (reader$y %||% "linear"), TRUE)), "r_y_not_linear")
  for (scale in list(sx, sy))
    need(is.null(scale$secondary.axis) || inherits(scale$secondary.axis, "waiver") ||
         axis_kind(scale) %in% c("linear", "log", "reverse", "date"), "r_secondary_axis")
  list(x = sx, y = sy)
}

check_ticks <- function(scales) {
  for (scale in scales) {
    words <- scale$get_labels()
    need(is.null(words) || is.character(words), "r_formula_ticks")
  }
}

# ggplot_build applies the scales before sorting lines and constructing steps.
# Undo them for both the data and ticks only after the geometry is known.
axis_values <- function(values, kind) {
  values <- as.numeric(values)
  switch(kind, log = 10^values, reverse = -values, values)
}

axis_fields <- function(params, scales, gt) {
  grob <- function(name) {
    i <- which(gt$layout$name == name)
    if (length(i) == 1L) gt$grobs[[i]]
  }
  # grid prints missing tick labels as "NA". Change the text only: a missing
  # category can coexist with a level whose value is the string "NA".
  tick_labels <- function(values) {
    text <- as.character(values)
    text[is.na(text)] <- "NA"
    as.list(text)
  }
  axis <- function(dim, opposite = FALSE) {
    scale <- scales[[dim]]
    panel <- params[[if (opposite) paste0(dim, ".sec") else dim]]
    kind <- axis_kind(scale)
    bounds <- params[[dim]]$continuous_range %||% params[[paste0(dim, ".range")]]
    remote <- params[[dim]]$position %in% c("top", "right")
    far <- xor(remote, opposite)
    side <- if (far) (if (dim == "x") "t" else "r") else (if (dim == "x") "b" else "l")
    title <- grob(paste0(dim, "lab-", side))
    title <- if (inherits(title, "titleGrob")) title$children[[1L]]$label else ""
    need(is.character(title), "r_formula_text")
    fields <- list(kind = kind, title = title,
                   limits = sort(axis_values(bounds, kind)))
    if (far) fields$far <- TRUE
    # element_blank() suppresses just the words. Keep the breaks and their
    # labels for editing even if the remaining ticks or grid are visible.
    cell <- grob(paste0("axis-", side))
    strips <- cell$children$axis$grobs
    captions <- Filter(function(g) inherits(g, "titleGrob"), strips)
    need(length(captions) <= 1L, "r_tick_text_rearranged")
    if (length(captions)) {
      text <- captions[[1L]]$children[[1L]]
      gp <- text$gp
      need(is.character(text$label), "r_formula_ticks")
      # An unused opposite edge, or a guide with no breaks, has no ink to
      # reject. Only inspect the face on an actual block of captions.
      face <- unique(as.integer(gp$font %||% 1L))
      need(length(face) == 1L && face %in% 1:4, "r_styled_ticks")
      align <- c(text$hjust, text$vjust)
      need(is.numeric(align) && length(align) == 2L && all(is.finite(align)),
           "r_tick_text_rearranged")
      # The guide can set its own angle and justification after theme resolution.
      # Measure on the same live device used to draw the text, not a fallback pdf.
      height <- convertHeight(grobHeight(textGrob("M", gp = gp)), "bigpts", valueOnly = TRUE)
      fields$caption <- list(order = gt$layout$z[gt$layout$name == paste0("axis-", side)],
                            labels = tick_labels(text$label), align = align,
                            angle = text$rot %% 360, cap_em = height / gp$fontsize,
                            line_step = 1.2 * gp$lineheight)
    } else {
      fields$hidden <- TRUE
      # A title can still follow an edge with no visible captions. Keep the
      # default text metrics in case the captions are made visible later.
      sample <- textGrob("M")
      cap <- convertHeight(grobHeight(sample), "bigpts", valueOnly = TRUE)
      fields$empty_anchor <- list(offset_pt = c(0, 0), cap_em = cap / get.gpar("fontsize")$fontsize,
                                  line_step = 1.2 * get.gpar("lineheight")$lineheight,
                                  align = switch(side, b=c(.5, 1), l=c(1, .5), t=c(.5, 0), r=c(0, .5)))
    }
    if (inherits(cell, "zeroGrob")) fields$no_guide <- TRUE
    if (xor(kind == "reverse", grepl(dim, params$reverse %||% "none", fixed = TRUE))) fields$invert <- TRUE
    if (kind == "category") {
      values <- scale$get_limits()
      centres <- as.numeric(scale$map(values))
      breaks <- scale$get_breaks()
      positions <- as.numeric(scale$map(breaks))
      selected <- order(positions, na.last = NA)
      if (!is.null(fields$caption)) fields$caption$values <- as.list(positions[!is.na(positions)])
      # Bar locators address all categories, including levels with no tick.
      if (!identical(positions[selected], centres)) fields$category_breaks <- as.list(positions[selected])
      return(c(fields, list(categories = as.list(as.character(values)),
                            major = as.list(centres), minor = list(),
                            labels = tick_labels(scale$get_labels(breaks)[selected]))))
    }
    breaks <- axis_values(panel$get_breaks(), kind)
    selected <- order(breaks, na.last = NA)
    if (!is.null(fields$caption)) fields$caption$values <- as.list(breaks[!is.na(breaks)])
    minor <- axis_values(panel$get_breaks_minor(), kind)
    c(fields, list(major = as.list(breaks[selected]), minor = as.list(sort(minor)),
                   labels = tick_labels(panel$get_labels()[selected])))
  }
  primary <- function(dim) {
    fields <- axis(dim)
    second <- scales[[dim]]$secondary.axis
    if (!is.null(second) && !inherits(second, "waiver")) fields$opposite <- axis(dim, TRUE)
    fields
  }
  list(x = primary("x"), y = primary("y"))
}
