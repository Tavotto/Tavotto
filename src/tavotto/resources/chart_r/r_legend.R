# 只接收各层声明过的离散映射。
check_guides <- function(built, layers) {
  mapped <- unlist(lapply(layers, function(layer) layer$guide$mapped %||% layer$guide$aesthetic))
  others <- setdiff(names(Filter(function(s) !is.null(s), list(colour = built$plot$scales$get_scales("colour"),
    alpha = built$plot$scales$get_scales("alpha"), linetype = built$plot$scales$get_scales("linetype"),
    linewidth = built$plot$scales$get_scales("linewidth")))), mapped)
  need(!length(others), "r_multiple_legends")
}

check_legend <- function(p, labels, el, guide) {
  if (!length(guide$levels)) return(invisible())
  scale <- guide$scale
  chosen <- p$guides$guides[[guide$aesthetic]]
  hidden <- function(guide) identical(guide, "none") || isFALSE(guide) || inherits(guide, "GuideNone")
  if (identical(el("legend.position"), "none") || hidden(chosen) || hidden(scale$guide))
    return(invisible())
  shown_labels <- scale$get_labels(scale$get_breaks())
  need(!is.language(shown_labels) && !any(vapply(shown_labels, is.language, TRUE)), "r_legend_formula_text")
  need(!any(vapply(list(scale$name, labels[[guide$aesthetic]], chosen$params$title), is.language, TRUE)),
       "r_legend_formula_title")
}

# A titleGrob keeps its four margins separate from the text's width and height.
# Measure the typeface on this device. Glyph advances are measured anew by the
# renderer, including after a change of label or font size.
legend_text <- function(g, side) {
  if (is.null(g) || inherits(g, "zeroGrob")) return(NULL)
  need(inherits(g, "titleGrob") && length(g$children) == 1L, "r_legend_unrecognised")
  text <- g$children[[1L]]
  need(identical(as.numeric(text$rot), 0), "r_legend_unrecognised")
  em <- text$gp$fontsize
  cap <- convertHeight(grobHeight(textGrob("M", gp = text$gp)), "bigpts", TRUE)
  descent <- convertHeight(g$heights[2] - grobHeight(text), "bigpts", TRUE)
  list(side = side, align = c(text$hjust, text$vjust),
       padding = c(bp(g$widths[1]), bp(g$heights[1]), bp(g$widths[3]), bp(g$heights[3])),
       metrics = c(cap, descent) / em)
}

# Read the grid from the final gtable. In particular the label, not the key,
# may be the tallest object in a row. Do not bake its size into the minimum.
legend_grid <- function(g, params) {
  m <- g$layout
  key <- which(grepl("^key-", m$name))
  label <- which(grepl("^label-", m$name))
  title <- which(m$name == "title")
  need(length(key) && length(label) %in% c(0L, length(key)), "r_legend_unrecognised")
  cols <- sort(unique(m$l[key]))
  rows <- sort(unique(m$t[key]))
  side <- function(i) {
    if (!length(i)) return("right")
    # A top title spans the left-hand labels as well as the keys. Compare
    # the title against the whole block, not just the first key column.
    cells <- c(key, label)
    if (m$r[i] < min(m$l[cells])) return("left")
    if (m$l[i] > max(m$r[cells])) return("right")
    if (m$b[i] < min(m$t[cells])) return("top")
    if (m$t[i] > max(m$b[cells])) return("bottom")
    refuse("r_legend_unrecognised")
  }
  k <- g$grobs[key]
  labels <- if (length(label)) g$grobs[label]
  horizontal <- if (length(label)) sign(m$l[label[1]] - cols[1]) else 0
  vertical <- if (length(label)) sign(m$t[label[1]] - rows[1]) else 0
  extent <- function(index, values, dim, tracks, step, count) {
    by_key <- vapply(k, function(x) attr(x, dim) %||% 0, 0)
    size <- vapply(values, function(v) max(by_key[index == v]), 0) * 72 / 2.54
    # Explicit ncol/nrow can reserve empty tracks even when breaks omits keys.
    # These have no glyph or label. Only the cell minimum and gap remain.
    if (!is.null(count) && count > length(values)) {
      blank <- max(values) + (2L + abs(step)) * seq_len(count - length(values))
      need(max(blank) < length(tracks), "r_legend_unrecognised")
      size <- c(size, vapply(blank, function(v) bp(tracks[v]), 0))
    }
    as.list(size)
  }
  widths <- extent(m$l[key], cols, "width", g$widths, horizontal, params$ncol)
  heights <- extent(m$t[key], rows, "height", g$heights, vertical, params$nrow)
  need(all(unlist(c(widths, heights)) > 0), "r_legend_key_size")
  need(!any(vapply(k, function(grob) !is.null(grob$vp), TRUE)), "r_legend_position")
  dx <- if (length(widths) > 1L) bp(g$widths[cols[1] + 1L + max(horizontal, 0)]) else 0
  dy <- if (length(heights) > 1L) bp(g$heights[rows[1] + 1L + max(vertical, 0)]) else 0
  text_side <- if (horizontal) (if (horizontal > 0) "right" else "left") else
    if (vertical < 0) "top" else "bottom"
  title_grob <- if (length(title)) g$grobs[[title]]
  background <- which(m$name == "background")
  grid <- list(widths = widths, heights = heights, gap = c(dx, dy),
               by_row = length(key) > 1L && m$t[key[2]] == rows[1],
               padding = c(bp(g$widths[1]), bp(g$heights[1]),
                           bp(g$widths[length(g$widths)]), bp(g$heights[length(g$heights)])),
               label = legend_text(labels[[1]], text_side), title = legend_text(title_grob, side(title)))
  words <- function(x) {
    if (inherits(x, "zeroGrob")) return("")
    label <- x$children[[1L]]$label
    need(!is.language(label) && !is.expression(label), "r_legend_formula_text")
    if (is.na(label)) "NA" else as.character(label)
  }
  font <- function(g) {
    if (is.null(g) || inherits(g, "zeroGrob")) return(NULL)
    gp <- g$children[[1L]]$gp
    list(size = gp$fontsize, step = gp$lineheight * 1.2, color = hex(gp$col),
         face = as.integer(gp$font %||% 1L))
  }
  frame <- if (length(background)) g$grobs[[background]]$gp
  edge <- hex(frame$col)
  tile <- k[[1L]]$children[[1L]]$gp
  outline <- hex(tile$col)
  # The key model stores the ink and the device supplies the opacity.
  # SVG admission and the full paint comparison independently check it.
  ink <- function(value) {
    if (is.null(value) || inherits(value, "GridPattern") || is.na(value)) return(hex(value))
    rgba <- col2rgb(value, alpha = TRUE)
    if (!rgba[4L]) "none" else sprintf("#%02X%02X%02X", rgba[1L], rgba[2L], rgba[3L])
  }
  list(grid = grid, labels = lapply(labels, words), title = if (length(title)) words(title_grob),
       label_font = font(labels[[1L]]), title_font = font(title_grob),
       key_width = bp(g$widths[cols[1L]]),
       backing = ink(tile$fill),
       backing_edge = if (outline != "none" && tile$lwd > 0) list(color = outline, width = tile$lwd * .75),
       frame = ink(frame$fill), edge = edge, width = if (edge != "none") frame$lwd * .75)
}

# Grobs may extend outside their allocated cells. Count the actual drawing
# stream on this device, including the rectangles in clipping definitions.
svg_position <- function(svg) {
  matches <- gregexpr("<(path|circle|rect|line|polyline|polygon|text) ", tail(svg(), 1L), perl = TRUE)[[1L]]
  sum(matches >= 0L)
}

# Count SVG elements immediately before and after drawing each guide. Unlike
# splitting the page at an x-coordinate, this also works for guides over data.
# The ranges are only used to attribute marks during verification.
draw_guides <- function(gt, guides, el, xs, ys, svg) {
  position <- el("legend.position") %||% "right"
  if (length(position) == 2L) position <- "inside"
  positions <- vapply(guides, function(g) g$position[1] %||% position, "")
  blocks <- list()
  draw <- function(g, i) {
    start <- svg_position(svg)
    blocks[[i]]$start <<- start
    grid.draw(g)
    blocks[[i]]$span <<- c(start, svg_position(svg))
    blocks[[i]]$start <<- NULL
  }
  swatch <- function(g, i, j) {
    offsets <- blocks[[i]]$swatches[[j]]
    blocks[[i]]$swatches[[j]] <<- c(offsets, svg_position(svg) - blocks[[i]]$start)
    grid.draw(g)
  }
  wrap_swatch <- function(g, i, j) {
    # A composite glyph can keep its rectangle and stroke in a nested gTree.
    if (!inherits(g, "rect")) {
      for (at in seq_along(g$children))
        g$children[[at]] <- wrap_swatch(g$children[[at]], i, j)
      return(g)
    }
    force(g); force(i); force(j)
    recordGrob(swatch(g, i, j), list(swatch = swatch, g = g, i = i, j = j), name = g$name)
  }
  wrap <- function(g, i) {
    force(g); force(i)
    recordGrob(draw(g, i), list(draw = draw, g = g, i = i))
  }
  for (i in which(grepl("^guide-box-", gt$layout$name))) {
    box <- gt$grobs[[i]]
    if (inherits(box, "zeroGrob")) next
    cell <- gt$layout[i, ]
    pos <- sub("^guide-box-", "", cell$name)
    rect <- c(xs[cell$l], ys[cell$t], xs[cell$r+1L] - xs[cell$l], ys[cell$b+1L] - ys[cell$t])
    indices <- which(positions == pos)
    m <- box$layout
    rows <- which(m$name == "guides")
    need(length(rows) == length(indices) && length(rows) > 0L, "r_legend_position")
    vertical <- length(unique(m$t[rows])) > 1L
    gap <- if (length(rows) == 1L) 0 else if (vertical) bp(box$heights[m$t[rows[1]]+1L]) else
      bp(box$widths[m$l[rows[1]]+1L])
    pad <- c(bp(box$widths[2]), bp(box$heights[2]), bp(box$widths[length(box$widths)-1L]),
             bp(box$heights[length(box$heights)-1L]))
    for (j in seq_along(rows)) {
      n <- rows[j]
      guide <- box$grobs[[n]]
      index <- indices[j]
      params <- guides[[index]]
      need(is.data.frame(params$key), "r_multiple_legends")
      info <- legend_grid(guide, params)
      info$grid <- c(info$grid, list(sample_fraction = .8, direction = if (vertical) "vertical" else "horizontal",
                     spacing = gap, align = guide$vp$justification, box_padding = pad,
                     position = c(as.numeric(box$vp$x), as.numeric(box$vp$y)),
                     justify = box$vp$justification))
      blocks[[length(blocks) + 1L]] <- c(info, list(rect = rect, side = pos, mapping = index,
                                                  levels = as.list(as.character(params$key$.value))))
      # Skip the cell paper. A point can precede a fitted band; a histogram
      # and its density can each paint a different rectangle in one key.
      cells <- which(grepl("^key-", guide$layout$name))
      blocks[[length(blocks)]]$swatches <- vector("list", length(cells))
      for (k in seq_along(cells)) {
        cell <- cells[k]
        children <- guide$grobs[[cell]]$children
        for (at in seq_along(children)[-1L])
          guide$grobs[[cell]]$children[[at]] <- wrap_swatch(children[[at]], length(blocks), k)
      }
      box$grobs[[n]] <- wrap(guide, length(blocks))
    }
    gt$grobs[[i]] <- box
  }
  grid.newpage()
  grid.draw(gt)
  blocks
}
