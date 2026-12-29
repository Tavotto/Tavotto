# 一张图只量一次键尺寸。只接受各层声明过的映射。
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
  need(!identical(el("legend.position"), "none") && !hidden(chosen) && !hidden(scale$guide),
       "r_legend_hidden")
  need((el("legend.position") %||% "right") == "right", "r_legend_position")
  shown_labels <- scale$get_labels(scale$get_breaks())
  need(!is.language(shown_labels) && !any(vapply(shown_labels, is.language, TRUE)), "r_legend_formula_text")
  need(!any(vapply(list(scale$name, labels[[guide$aesthetic]], chosen$params$title), is.language, TRUE)),
       "r_legend_formula_title")
  title_text <- el("legend.title")
  need(blank(title_text) || (prop(title_text, "hjust") %||% 0) == 0, "r_legend_title_align")
  need((el("legend.title.position") %||% "top") == "top" && (chosen$params$title.position %||% "top") == "top",
       "r_legend_title_position")
}

# 图例在它那一段版面里的竖向对齐比例（0 靠下、1 靠上），由 ggplot 按主题算好放在图例的视口上
legend_layout <- function(gt, cells) {
  legend_align <- NULL
  box <- which(grepl("^guide-box-right|^guide-box$", gt$layout$name) & !vapply(gt$grobs, inherits, TRUE, "zeroGrob"))
  if (length(box) == 1L) {
    height <- gt$grobs[[box]]$vp$y
    need(!is.null(height) && identical(unitType(height), "npc"), "r_legend_position")
    legend_align <- as.numeric(height)
    # 图例比它那一段还高时照样整个画出、按对齐比例向两头伸出：记下它实际占的范围
    parts <- gt$grobs[[box]]$heights
    tall <- sum(bp(parts[unitType(parts) != "null"]))
    spare <- cells$legend$y1 - cells$legend$y0 - tall
    if (spare < 0) {
      cells$legend$y0 <- cells$legend$y0 + (1 - legend_align) * spare
      cells$legend$y1 <- cells$legend$y0 + tall
    }
  }
  list(align = legend_align, cells = cells)
}

legend_key <- function(layers, el) {
  if (!any(vapply(layers, function(layer) length(layer$guide$levels) > 0L, TRUE))) return(NULL)
  list(width = bp(el("legend.key.width") %||% el("legend.key.size")),
       height = bp(el("legend.key.height") %||% el("legend.key.size")))
}
