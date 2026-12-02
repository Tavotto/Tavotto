ggplot_errorbar_caps <- function(line, flipped) {
  line <- if (is.null(line$tavotto_cap_base)) line else line$tavotto_cap_base
  runs <- rle(line$id)
  if (length(unique(flipped)) != 1L || !is.logical(flipped) || anyNA(flipped) ||
      any(runs$lengths != 8L) || anyDuplicated(runs$values)) return(NULL)
  points <- matrix(seq_along(line$id), nrow = 8L)
  horizontal <- isTRUE(flipped[[1L]])
  along <- as.numeric(if (horizontal) line$y else line$x)
  across <- as.numeric(if (horizontal) line$x else line$y)
  ends <- points[c(1L, 2L, 4L, 5L, 7L, 8L), , drop = FALSE]
  separators <- points[c(3L, 6L), , drop = FALSE]
  if (!all(is.finite(along[ends]) & is.finite(across[ends])) ||
      !all(is.na(along[separators]) & is.na(across[separators])) ||
      !all(along[points[4L, ]] == along[points[5L, ]]) ||
      !all(across[points[1L, ]] == across[points[4L, ]] &
           across[points[2L, ]] == across[points[4L, ]] &
           across[points[7L, ]] == across[points[5L, ]] &
           across[points[8L, ]] == across[points[5L, ]])) return(NULL)
  list(points = points, axis = if (horizontal) "y" else "x")
}

ggplot_cap_span <- function(line, caps, row = 1L) {
  if (!is.null(line$tavotto_cap_spans)) return(line$tavotto_cap_spans[row])
  positions <- line[[caps$axis]]
  positions[caps$points[2L, row]] - positions[caps$points[1L, row]]
}

ggplot_errorbar_visible <- function(line, rows) {
  authored <- line$tavotto_errorbar_visible
  if (is.null(authored)) return(TRUE)
  selected <- unique(authored[rows])
  if (length(selected) == 1L) selected
}

ggplot_edit_errorbar_caps <- function(line, caps, length_pt, width_pt, visibility = NULL) {
  points <- caps$points
  count <- ncol(points)
  authored <- line$tavotto_cap_style
  shown <- line$tavotto_errorbar_visible
  base <- if (is.null(line$tavotto_cap_base)) line else line$tavotto_cap_base
  line <- base
  length_pt <- rep_len(if (is.null(length_pt)) NA_real_ else length_pt, count)
  width_pt <- rep_len(if (is.null(width_pt)) NA_real_ else width_pt, count)
  if (!is.null(authored)) {
    absent <- is.na(length_pt)
    length_pt[absent] <- authored$length[absent]
    absent <- is.na(width_pt)
    width_pt[absent] <- authored$width[absent]
  }
  resized <- which(!is.na(length_pt))
  spans <- ggplot_cap_span(line, caps, seq_len(count))
  if (length(resized)) {
    spans[resized] <- grid::unit(length_pt[resized] / 72, "inches")
    positions <- line[[caps$axis]]
    centre <- positions[points[c(4L, 4L, 5L, 5L), resized, drop = FALSE]]
    offsets <- rep(c(-1, 1), 2L) * rep(length_pt[resized], each = 4L) / 144
    positions[points[c(1L, 2L, 7L, 8L), resized, drop = FALSE]] <- centre + grid::unit(offsets, "inches")
    line[[caps$axis]] <- positions
  }
  line$tavotto_cap_spans <- spans
  hidden <- !is.na(length_pt) & length_pt == 0
  if (any(hidden) || any(!is.na(width_pt))) {
    segments <- matrix(points[c(1L, 2L, 4L, 5L, 7L, 8L), , drop = FALSE], nrow = 2L)
    rows <- rep(seq_len(count), each = 3L)
    is_cap <- rep(c(TRUE, FALSE, TRUE), count)
    visible <- !hidden[rows] | !is_cap
    indices <- segments[, visible, drop = FALSE]
    line$x <- line$x[indices]
    line$y <- line$y[indices]
    line$id <- rep(seq_len(ncol(indices)), each = 2L)
    line$tavotto_cap_rows <- rep(rows[visible], each = 2L)
    for (key in names(line$gp)) {
      value <- line$gp[[key]]
      if (length(value) != 1L) {
        line$gp[[key]] <- rep_len(value, count)[rows[visible]]
      }
    }
    thickened <- is_cap[visible] & !is.na(width_pt[rows[visible]])
    if (any(thickened)) {
      stroke <- rep_len(line$gp$lwd, ncol(indices))
      stroke[thickened] <- width_pt[rows[visible][thickened]] / ggplot_lwd_pt
      line$gp$lwd <- stroke
    }
  }
  line$tavotto_cap_base <- base
  line$tavotto_cap_style <- list(length = length_pt, width = width_pt)
  if (!is.null(shown) || !is.null(visibility)) {
    shown <- shown %||% rep(TRUE, count)
    if (!is.null(visibility)) {
      visibility <- rep_len(as.logical(visibility), count)
      selected <- which(!is.na(visibility))
      shown[selected] <- visibility[selected]
    }
    line$tavotto_errorbar_visible <- shown
    if (any(!shown)) {
      rows <- line$tavotto_cap_rows %||% rep(seq_len(count), each = 8L)
      strokes <- unique(line$id)
      masked <- !shown[rows[match(strokes, line$id)]]
      colour <- rep_len(line$gp$col, length(strokes))
      colour[masked] <- scales::alpha(colour[masked], 0)
      line$gp$col <- colour
    }
  }
  line
}

ggplot_interval_paint <- function(base, count, values) {
  values <- lapply(values, rep_len, length.out = count)
  if (!is.null(values$linewidth) || !is.null(values$alpha) || !is.null(values$color)) {
    if (!is.null(values$linewidth)) {
      width <- rep_len(base$gp$lwd, count)
      rows <- which(!is.na(values$linewidth))
      width[rows] <- values$linewidth[rows] / ggplot_lwd_pt
      base$gp$lwd <- width
    }
    if (!is.null(values$color) || !is.null(values$alpha)) {
      colours <- rep_len(base$gp$col, count)
      rows <- which(!is.na(values$color))
      if (length(rows)) {
        # Colour and opacity are separate edits, including when alpha is mapped per row.
        alpha <- grDevices::col2rgb(colours[rows], alpha = TRUE)[4L, ] / 255
        colours[rows] <- scales::alpha(values$color[rows], alpha)
      }
      rows <- which(!is.na(values$alpha))
      colours[rows] <- scales::alpha(colours[rows], values$alpha[rows])
      base$gp$col <- colours
    }
  }
  base
}

ggplot_edit_errorbar_group_styles <- function(line, caps, values) {
  line$tavotto_cap_base <- ggplot_interval_paint(
    line$tavotto_cap_base %||% line, ncol(caps$points), values
  )
  ggplot_edit_errorbar_caps(line, caps, values$capsize, values$cap_thickness, values$visible)
}

ggplot_apply_errorbar_caps <- function(line, rows, layout, panel_id, values) {
  caps <- ggplot_errorbar_caps(line, rows$flipped_aes)
  if (is.null(caps)) stop("Tavotto could not match the original R error bar geometry.")
  ggplot_edit_errorbar_group_styles(line, caps, values)
}

ggplot_plain_segments <- function(line) {
  if (!inherits(line, "segments") || !is.null(line$arrow) || !is.null(line$vp) ||
      !length(line$x0) || length(line$x0) > 2048L) return(FALSE)
  points <- lapply(line[c("x0", "x1", "y0", "y1")], as.numeric)
  all(lengths(points) == length(line$x0)) && all(is.finite(unlist(points)))
}

ggplot_linerange_endpoints <- function(line, flipped) {
  if (!ggplot_plain_segments(line) ||
      length(unique(flipped)) != 1L || !is.logical(flipped) || anyNA(flipped)) return(NULL)
  along <- if (isTRUE(flipped[[1L]])) "y" else "x"
  across <- if (along == "x") "y" else "x"
  positions <- lapply(line[c(paste0(along, c(0, 1)), paste0(across, c(0, 1)))], as.numeric)
  if (!identical(positions[[1L]], positions[[2L]])) return(NULL)
  list(axis = along, along = positions[[1L]], start = positions[[3L]], end = positions[[4L]])
}

ggplot_interval_rows_match <- function(endpoints, rows, layout, panel) {
  along <- endpoints$axis
  across <- if (along == "x") "y" else "x"
  ends <- paste0(across, c("min", "max"))
  fields <- c(along, ends)
  if (length(endpoints$along) != nrow(rows) || !all(fields %in% names(rows))) return(FALSE)
  projected <- layout$coord$transform(rows[fields], layout$panel_params[[panel]])
  isTRUE(all.equal(endpoints$along, projected[[along]])) &&
    isTRUE(all.equal(endpoints$start, projected[[ends[[1L]]]])) &&
    isTRUE(all.equal(endpoints$end, projected[[ends[[2L]]]]))
}

# A stock point range wraps the interval and its independent centre mark in
# one grob. Both share the panel viewport. Only the interval is edited here.
ggplot_pointrange_parts <- function(grob) {
  if (inherits(grob, "gTree") && is.null(grob$vp) && length(grob$children) == 2L &&
      inherits(grob$children[[1L]], "segments") && inherits(grob$children[[2L]], "points")) {
    grob$children
  }
}

ggplot_linerange_segment <- function(grob) {
  if (inherits(grob, "segments")) return(grob)
  ggplot_pointrange_parts(grob)[[1L]]
}

ggplot_segment_paths <- function(line) {
  index <- rep(seq_along(line$x0), each = 2L)
  end <- rep(c(FALSE, TRUE), length(line$x0))
  x <- line$x0[index]
  y <- line$y0[index]
  x[end] <- line$x1
  y[end] <- line$y1
  list(x = x, y = y, id = index)
}

# A stock capless interval is one native segment per drawn row. Keep the
# original segment coordinates and preserve authored paint while it is hidden.
ggplot_edit_linerange <- function(line, values) {
  base <- line$tavotto_linerange_base %||% line
  count <- length(base$x0)
  if (!inherits(base, "segments") || count == 0L) stop("The native R line range changed.")
  shown <- line$tavotto_errorbar_visible %||% rep(TRUE, count)
  if (!is.null(values$visible)) {
    visibility <- rep_len(as.logical(values$visible), count)
    selected <- which(!is.na(visibility))
    shown[selected] <- visibility[selected]
  }
  line <- ggplot_interval_paint(base, count, values)
  line$tavotto_linerange_base <- line
  line$tavotto_errorbar_visible <- shown
  if (any(!shown)) {
    pigments <- rep_len(line$gp$col, count)
    pigments[!shown] <- scales::alpha(pigments[!shown], 0)
    line$gp$col <- pigments
  }
  line
}

ggplot_edit_linerange_grob <- function(grob, values) {
  line <- ggplot_edit_linerange(ggplot_linerange_segment(grob), values)
  if (inherits(grob, "segments")) return(line)
  grob$children[[1L]] <- line
  grob
}

ggplot_apply_linerange_style <- function(grob, rows, layout, panel_id, values) {
  endpoints <- ggplot_linerange_endpoints(ggplot_linerange_segment(grob), rows$flipped_aes)
  if (is.null(endpoints) || (any(lengths(values) > 1L) &&
                             !ggplot_interval_rows_match(endpoints, rows, layout, panel_id))) {
    stop("Tavotto could not match the original R line range.")
  }
  ggplot_edit_linerange_grob(grob, values)
}
