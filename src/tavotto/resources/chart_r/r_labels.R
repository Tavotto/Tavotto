# 文字按排版后的数据行定位。即使某行没有画出文字，后面的行也沿用原行号。
read_labels <- function(data, painted, scale, layer) {
  unit <- ggplot2:::resolve_text_unit(layer$computed_geom_params$size.unit %||% "mm")
  annotation <- isFALSE(layer$inherit.aes)
  if (annotation) {
    painted$.face <- as.integer(gpar(fontface = painted$fontface)$font)
    need(all(painted$.face %in% 1:4), "r_styled_text")
  }
  list(data = painted, annotation = annotation,
       guide = list(aesthetic = "colour", levels = character(), unit = unit))
}

# Only an independent GeomText layer can grant permission for these faces.
# Bind the actual panel grob to its layer and check the remaining rows after
# the geom has filtered missing data and our wrapper has hidden its rows.
watch_annotation_faces <- function(gt, layers, svg) {
  drawn <- list()
  draw <- function(g, owner) {
    start <- svg_position(svg)
    grid.draw(g)
    drawn[[owner]] <<- list(span = c(start, svg_position(svg)))
  }
  wrap <- function(g, owner) {
    force(owner)
    recordGrob(draw(g, owner), list(draw = draw, g = g, owner = owner), name = g$name)
  }
  for (layer in layers) {
    if (!isTRUE(layer$annotation)) next
    d <- layer$data
    rows <- complete.cases(d[c("x", "y", "label", "angle")]) & (d$.tavotto_visible %||% TRUE)
    if (!any(d$.face[rows] != 1L)) next
    panel <- which(gt$layout$name == "panel")
    need(length(panel) == 1L, "r_styled_text")
    # ggplot2 places a background and a spacer before the layer grobs,
    # then another spacer and the border. Don't guess for other layouts.
    children <- gt$grobs[[panel]]$children
    need(length(children) == length(layers) + 4L, "r_styled_text")
    at <- layer$index + 2L
    g <- children[[at]]
    need(inherits(g, "text") && identical(as.character(g$label), as.character(d$label[rows])) &&
         identical(as.integer(g$gp$font), d$.face[rows]), "r_styled_text")
    gt$grobs[[panel]]$children[[at]] <- wrap(g, paste0("annotation-", layer$index))
  }
  list(table = gt, faces = function() drawn)
}

label_fields <- function(layer) {
  d <- layer$data
  words <- as.character(d$label)
  shown <- !is.na(words) & nzchar(trimws(words)) & !is.na(d$x) & !is.na(d$y) & !is.na(d$angle)
  need(all(is.finite(d$x[shown]) & is.finite(d$y[shown]) & is.finite(d$angle[shown]) &
           is.finite(d$size[shown]) & d$size[shown] > 0 & !grepl("[\r\n]", words[shown])), "r_label_layout")
  rows <- which(shown)
  if (!length(rows)) return(list())
  # svglite 不在 SVG 中写出基线上下的墨迹范围。按原设备逐字量，防止漏掉下伸笔画的裁切。
  size <- d$size[rows] * layer$guide$unit
  svglite::svgstring()
  on.exit(invisible(dev.off()))
  pushViewport(viewport(gp = gpar(fontsize = size, fontfamily = d$family[rows], fontface = d$fontface[rows])))
  ink <- calcStringMetric(words[rows])
  popViewport()
  lapply(seq_along(rows), function(j) {
    i <- rows[j]
    result <- list(row = i, text = words[i], x = as.numeric(d$x[i]), y = as.numeric(d$y[i]),
                   size = size[j], color = hex(d$colour[i]), ascent = 72 * ink$ascent[j], descent = 72 * ink$descent[j])
    if (layer$annotation) {
      result$annotation <- TRUE
      if (d$.face[i] != 1L) result$face <- d$.face[i]
      if (isFALSE(d$.tavotto_visible[i])) {
        at <- match(d$.tavotto_anchor[i], c(0, .5, 1))
        need(!is.na(at) && is.finite(d$.tavotto_label_x[i]) && is.finite(d$.tavotto_label_y[i]), "r_label_layout")
        result$hidden <- list(x = d$.tavotto_label_x[i], y = d$.tavotto_label_y[i],
                              angle = d$angle[i], align = c("left", "center", "right")[at])
      }
    }
    result
  })
}

label_reader <- list(
  name = "labels", geoms = "GeomText",
  x = c("category", "linear", "date"), y = c("category", "linear", "date"),
  flip = TRUE, scale = function(guide) list(unit = guide$unit),
  check = function(layer) {
    need(!isTRUE(layer$geom_params$parse), "r_formula_text")
    need(!isTRUE(layer$geom_params$check_overlap), "r_label_layout")
    need(!inherits(layer$position, c("PositionJitter", "PositionJitterdodge")), "r_label_layout")
  },
  check_data = function(d) need(!is.expression(d$label) && !is.list(d$label), "r_formula_text"),
  read = read_labels, locate = function(layer, axes) layer, fields = label_fields
)
