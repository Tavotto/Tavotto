# 文字的可表达性和标题条带尺寸。
check_labels <- function(labels) {
  need(is.null(labels[["tag"]]), "r_figure_titles")
  for (name in c("title", "subtitle", "caption")) need(is.null(labels[[name]]) || is.character(labels[[name]]), "r_formula_text")
  for (name in c("x", "y")) need(is.null(labels[[name]]) || is.character(labels[[name]]), "r_formula_text")
}

# 字号翻倍后标题、副标题、图注那一格多高：条带高里随字号走的部分。要在出图的设备上量
measure_titles <- function(p, el) {
  doubled <- list()
  for (name in c("title", "subtitle", "caption")) {
    e <- el(paste0("plot.", name))
    if (blank(e)) next
    larger <- do.call(ggplot2::theme, setNames(list(ggplot2::element_text(size = 2 * prop(e, "size"))), paste0("plot.", name)))
    larger <- ggplotGrob(p + larger)
    row <- larger$layout$t[larger$layout$name == name]
    if (length(row) == 1L) doubled[[name]] <- convertHeight(larger$heights[row], "bigpts", valueOnly = TRUE)
  }
  doubled
}

# 图标题、副标题、图注：画出来的才记
read_titles <- function(labels, el, doubled) {
  titles <- list()
  for (name in c("title", "subtitle", "caption")) {
    e <- el(paste0("plot.", name))
    # 只有空行的标题不画字，和空串一样不记
    if (is.null(labels[[name]]) || !nzchar(trimws(labels[[name]])) || blank(e)) next
    hjust <- prop(e, "hjust") %||% 0
    need(hjust %in% c(0, 0.5, 1), "r_title_align")
    titles[[length(titles) + 1L]] <- list(name = name, text = labels[[name]], size = prop(e, "size"),
                                          color = hex(prop(e, "colour")), hjust = hjust,
                                          doubled = doubled[[name]],
                                          margin_top = bp(prop(e, "margin")[1L]), lineheight = prop(e, "lineheight"))
  }
  titles
}
