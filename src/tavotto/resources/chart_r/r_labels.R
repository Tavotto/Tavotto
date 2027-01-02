# 文字按排版后的数据行定位。即使某行没有画出文字，后面的行也沿用原行号。
read_labels <- function(data, painted, scale, layer) {
  unit <- ggplot2:::resolve_text_unit(layer$computed_geom_params$size.unit %||% "mm")
  list(data = painted, guide = list(aesthetic = "colour", levels = character(), unit = unit))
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
    list(row = i, text = words[i], x = as.numeric(d$x[i]), y = as.numeric(d$y[i]),
         size = size[j], color = hex(d$colour[i]), ascent = 72 * ink$ascent[j], descent = 72 * ink$descent[j])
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
