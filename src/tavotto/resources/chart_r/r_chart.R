# 从以 print(p) 结尾的 ggplot2 脚本读出柱图：theme 与 gtable 给尺寸和样式，层数据给柱。
# 用法：Rscript r_chart.R <脚本> <输出目录> [宽in 高in]
# 输出 r.json 与 source.svg（R 自己画的那张，文字与图例色块的落点从它读）。
# 表达不了的图只写 {"refuse": {code, params}}，不近似画。
suppressPackageStartupMessages({library(ggplot2); library(grid); library(svglite); library(jsonlite)})
args <- commandArgs(trailingOnly = TRUE)
script <- normalizePath(args[1])
out <- normalizePath(args[2])
size <- if (length(args) > 3) as.numeric(args[3:4]) else c(5, 4)

finish <- function(value) {
  writeLines(toJSON(value, auto_unbox = TRUE, digits = NA, null = "null"), file.path(out, "r.json"), useBytes = TRUE)
  quit(save = "no", status = 0)
}
refuse <- function(code, ...) finish(list(refuse = list(code = code, params = list(...))))
need <- function(ok, code, ...) if (!isTRUE(ok)) refuse(code, ...)

shown <- list()
user <- new.env(parent = globalenv())
user$print <- function(x, ...) if (inherits(x, "ggplot")) shown[[length(shown) + 1L]] <<- x else base::print(x, ...)
pdf(NULL)
# 校验写好的副本时脚本在别处，工作目录仍要是原脚本所在目录
home <- Sys.getenv("TAVOTTO_SCRIPT_DIR")
if (nzchar(home)) setwd(home)
sys.source(script, user, chdir = !nzchar(home))
need(length(shown) == 1L, "r_print_count", count = length(shown))
p <- shown[[1L]]

# ---- 这次的结果能不能按输入记下来再用 ----------------------------------------
# 只认得清读了什么的写法：调用全在下面这张表里、数据只从写死路径的现成文件读。
# 其余（联网、随机、当前时间、source、自定义函数、认不出的调用）一律不记。
readers <- c("read.csv", "read.csv2", "read.delim", "read.table")
pure <- c(readers, "library", "ggplot", "aes", "geom_col", "geom_bar", "labs", "ggtitle", "xlab", "ylab", "theme",
          "margin", "unit", "guides", "guide_legend", "guide_axis", "position_dodge", "position_dodge2",
          "position_stack", "position_fill", "position_identity", "expansion", "expand_limits", "coord_cartesian",
          "coord_flip", "ylim", "xlim", "lims", "data.frame", "c", "rep", "factor", "paste", "paste0", "seq",
          "seq_len", "list", "print", "levels", "as.numeric",
          "{", "(", "<-", "=", "+", "-", "*", "/", "^", "$", "[", "[[", ":")
unsafe <- "^(Sys\\.|\\.Random|runif|rnorm|rbinom|rpois|rexp|sample|date$|jitter)"
inputs <- function() {
  base <- if (nzchar(home)) getwd() else dirname(script)
  reads <- character()
  walk <- function(e) {
    if (is.symbol(e)) stopifnot(!grepl(unsafe, as.character(e)))
    if (!is.call(e)) return(invisible())
    head <- e[[1]]
    if (is.call(head) && identical(head[[1]], as.name("::")) && identical(head[[2]], as.name("ggplot2"))) head <- head[[3]]
    stopifnot(is.symbol(head))
    name <- as.character(head)
    stopifnot(name %in% pure || grepl("^(theme_|element_|scale_(fill|colour|color|x|y)_)", name))
    if (name == "library") stopifnot(length(e) == 2L, identical(as.character(e[[2]]), "ggplot2"))
    if (name %in% readers) {
      file <- e[[2]]
      stopifnot(is.character(file))
      if (!grepl("^(/|~|[A-Za-z]:)", file)) file <- file.path(base, file)
      stopifnot(file.exists(file))
      reads <<- c(reads, normalizePath(file))
    }
    for (argument in as.list(e)[-1]) walk(argument)
  }
  for (statement in parse(script, keep.source = FALSE)) walk(statement)
  list(reads = as.list(reads), rhome = R.home(), libraries = as.list(.libPaths()),
       packages = as.list(unname(vapply(loadedNamespaces(), function(n)
         if (n == "base") file.path(R.home(), "library", "base") else getNamespaceInfo(n, "path"), ""))))
}

# ---- 能表达的范围 ------------------------------------------------------------
need(length(p$layers) == 1L, "r_layer_count")
layer <- p$layers[[1L]]
fixed <- layer$aes_params$fill # a gradient arrives alone or wrapped in a list
need(!inherits(fixed, "GridPattern") && !(is.list(fixed) && any(vapply(fixed, inherits, TRUE, "GridPattern"))),
     "r_gradient_fill")
need(inherits(layer$geom, "GeomCol") || inherits(layer$geom, "GeomBar"), "r_not_bar")
need(class(layer$position)[1L] %in% c("PositionDodge", "PositionDodge2", "PositionIdentity", "PositionStack"), "r_bar_position")
need(inherits(p$facet, "FacetNull"), "r_facet")
need(identical(class(p$coordinates)[1L], "CoordCartesian"), "r_coordinates")
# 本工具写过单根改色的脚本：分组和能力判断按改色前的图，改过的颜色逐根报出来
bare <- p
class(bare) <- setdiff(class(bare), "tavotto_bar")
built <- ggplot_build(bare)
data <- built$data[[1L]]
painted <- if (inherits(p, "tavotto_bar")) ggplot_build(p)$data[[1L]] else data
need(nrow(data) > 0L && !anyNA(data[c("xmin", "xmax", "ymin", "ymax", "fill")]), "r_missing_values")
sx <- built$layout$panel_scales_x[[1L]]
sy <- built$layout$panel_scales_y[[1L]]
need(sx$is_discrete(), "r_x_not_categorical")
need(!sy$is_discrete() && identical(sy$get_transformation()$name, "identity"), "r_y_not_linear")
need(is.null(sx$secondary.axis) || inherits(sx$secondary.axis, "waiver"), "r_secondary_axis")
need(is.null(sy$secondary.axis) || inherits(sy$secondary.axis, "waiver"), "r_secondary_axis")
need(all(data$ymin == 0 | data$ymax == 0), "r_stacked_bars")
need(all(is.na(data$alpha) | data$alpha == 1), "r_translucent_bars")

fill_scale <- built$plot$scales$get_scales("fill")
levels_shown <- if (is.null(fill_scale)) character(0) else as.character(fill_scale$get_limits())
if (length(levels_shown)) {
  need(fill_scale$is_discrete(), "r_continuous_fill")
  fills <- fill_scale$map(fill_scale$get_limits())
  need(!anyDuplicated(fills), "r_shared_group_colour")
  level_of <- match(data$fill, fills)
  need(!anyNA(level_of), "r_bar_colour_not_in_legend")
  need(identical(as.character(fill_scale$get_breaks()), levels_shown),
       "r_legend_subset")
} else {
  need(length(unique(data$fill)) == 1L, "r_fill_without_legend")
  fills <- data$fill[1L]
  level_of <- rep(1L, nrow(data))
}
others <- setdiff(names(Filter(function(s) !is.null(s), list(colour = built$plot$scales$get_scales("colour"),
  alpha = built$plot$scales$get_scales("alpha"), linetype = built$plot$scales$get_scales("linetype"),
  linewidth = built$plot$scales$get_scales("linewidth")))), character(0))
need(!length(others), "r_multiple_legends")

theme <- ggplot2:::complete_theme(p$theme)
el <- function(name) calc_element(name, theme)
blank <- function(e) is.null(e) || inherits(e, "element_blank") || inherits(e, "ggplot2::element_blank")
prop <- function(e, name) if (isS4(e) || inherits(e, "S7_object")) S7::prop(e, name) else e[[name]]
labels <- built$plot$labels
need(is.null(labels[["tag"]]), "r_figure_titles")
for (name in c("title", "subtitle", "caption")) need(is.null(labels[[name]]) || is.character(labels[[name]]), "r_formula_text")
for (name in c("x", "y")) need(is.null(labels[[name]]) || is.character(labels[[name]]), "r_formula_text")
need(is.character(sx$get_labels()), "r_formula_ticks")
for (name in c("axis.text.x.bottom", "axis.text.y.left")) {
  e <- el(name)
  need(!blank(e), "r_hidden_ticks")
  # slanted category names are read off the drawing; value labels stay level
  need(name == "axis.text.x.bottom" || (prop(e, "angle") %||% 0) == 0, "r_rotated_ticks")
  need((prop(e, "face") %||% "plain") == "plain", "r_styled_ticks")
}
if (length(levels_shown)) {
  hidden <- function(guide) identical(guide, "none") || isFALSE(guide) || inherits(guide, "GuideNone")
  need(!identical(el("legend.position"), "none") && !hidden(p$guides$guides$fill) && !hidden(fill_scale$guide),
       "r_legend_hidden")
  need((el("legend.position") %||% "right") == "right", "r_legend_position")
  shown_labels <- fill_scale$get_labels(fill_scale$get_breaks())
  need(!is.language(shown_labels) && !any(vapply(shown_labels, is.language, TRUE)), "r_legend_formula_text")
  need(!any(vapply(list(fill_scale$name, labels$fill, p$guides$guides$fill$params$title), is.language, TRUE)),
       "r_legend_formula_title")
  title_text <- el("legend.title")
  need(blank(title_text) || (prop(title_text, "hjust") %||% 0) == 0, "r_legend_title_align")
  need((el("legend.title.position") %||% "top") == "top" && (p$guides$guides$fill$params$title.position %||% "top") == "top",
       "r_legend_title_position")
}

hex <- function(colour) {
  need(!inherits(colour, "GridPattern"), "r_gradient_fill")
  if (is.null(colour) || is.na(colour)) return("none")
  rgb <- col2rgb(colour, alpha = TRUE)
  need(rgb[4L] %in% c(0L, 255L), "r_translucent_colour")
  if (rgb[4L] == 0L) "none" else sprintf("#%02X%02X%02X", rgb[1L], rgb[2L], rgb[3L])
}
stroke <- function(linewidth) linewidth * ggplot2::.pt * 0.75 # mm -> bigpts
bp <- function(u) convertUnit(u, "bigpts", valueOnly = TRUE)

# ---- 版面：gtable 每个格子在页面上的位置（bigpts，左上角为原点） ---------------
W <- size[1L] * 72
H <- size[2L] * 72
svg_file <- file.path(out, "source.svg")
svglite(svg_file, width = size[1L], height = size[2L])
gt <- ggplotGrob(p)
need(!isTRUE(gt$respect), "r_fixed_aspect")
spans <- function(units, total, convert) {
  null <- unitType(units) == "null"
  fixed <- vapply(seq_along(units), function(i) if (null[i]) 0 else convert(units[i], "bigpts", valueOnly = TRUE), 0)
  share <- ifelse(null, as.numeric(units), 0)
  if (sum(share) > 0) fixed <- fixed + share / sum(share) * (total - sum(fixed))
  c(0, cumsum(fixed))
}
xs <- spans(gt$widths, W, convertWidth)
ys <- spans(gt$heights, H, convertHeight)
# 字号翻倍后标题、副标题、图注那一格多高：条带高里随字号走的部分。要在出图的设备上量
doubled <- list()
for (name in c("title", "subtitle", "caption")) {
  e <- el(paste0("plot.", name))
  if (blank(e)) next
  larger <- do.call(ggplot2::theme, setNames(list(ggplot2::element_text(size = 2 * prop(e, "size"))), paste0("plot.", name)))
  larger <- ggplotGrob(p + larger)
  row <- larger$layout$t[larger$layout$name == name]
  if (length(row) == 1L) doubled[[name]] <- convertHeight(larger$heights[row], "bigpts", valueOnly = TRUE)
}
grid.newpage()
grid.draw(gt)
invisible(dev.off())
cell <- function(pattern) {
  i <- which(grepl(pattern, gt$layout$name) & !vapply(gt$grobs, inherits, TRUE, "zeroGrob"))
  if (length(i) != 1L) return(NULL)
  l <- gt$layout[i, ]
  list(x0 = xs[l$l], x1 = xs[l$r + 1L], y0 = ys[l$t], y1 = ys[l$b + 1L])
}
cells <- list(title = cell("^title$"), subtitle = cell("^subtitle$"), caption = cell("^caption$"),
              panel = cell("^panel"), xlab = cell("^xlab-b"), ylab = cell("^ylab-l"), axis_x = cell("^axis-b"),
              axis_y = cell("^axis-l"), legend = cell("^guide-box-right|^guide-box$"))
need(!is.null(cells$panel) && !is.null(cells$axis_x) && !is.null(cells$axis_y), "r_layout_unrecognised")

params <- built$layout$panel_params[[1L]]
positions <- as.numeric(sx$map(sx$get_limits()))
categories <- as.character(sx$get_limits())
category_of <- match(round((data$xmin + data$xmax) / 2), positions)
need(!anyNA(category_of), "r_bar_without_category")
need(!anyDuplicated(paste(category_of, level_of)), "r_duplicate_bar")

grid_line <- function(name) {
  e <- el(name)
  if (blank(e)) return(NULL)
  need(prop(e, "linetype") %in% list(1, "solid"), "r_dashed_grid")
  list(visible = TRUE, color = hex(prop(e, "colour")), linestyle = "-", linewidth = stroke(prop(e, "linewidth")))
}
ticks <- function(dim, side) {
  line <- el(sprintf("axis.ticks.%s.%s", dim, side))
  if (blank(line)) return(NULL)
  cap <- tryCatch(prop(line, "lineend"), error = function(err) NULL)
  list(color = hex(prop(line, "colour")), width = stroke(prop(line, "linewidth")),
       length = bp(el(sprintf("axis.ticks.length.%s.%s", dim, side))),
       cap = if (is.null(cap) || is.na(cap)) "butt" else cap)
}
text <- function(name) {
  e <- el(name)
  if (blank(e)) return(NULL)
  list(size = prop(e, "size"), color = hex(prop(e, "colour")))
}
edge <- function(name) {
  e <- el(name)
  if (blank(e)) return(NULL)
  # 线端（线）与转角（框）：主题不写时，线是平头，框是 R 默认的圆角。
  end <- function(key, otherwise) {
    value <- tryCatch(prop(e, key), error = function(err) NULL)
    if (is.null(value) || is.na(value)) otherwise else value
  }
  list(
    color = hex(prop(e, "colour")), width = stroke(prop(e, "linewidth")),
    cap = end("lineend", "butt"), join = end("linejoin", "round")
  )
}
# 图标题、副标题、图注：画出来的才记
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
background <- el("panel.background")
page <- el("plot.background")
need(blank(page) || hex(prop(page, "fill")) %in% c("#FFFFFF", "none"), "r_page_background")

# 图例在它那一段版面里的竖向对齐比例（0 靠下、1 靠上），由 ggplot 按主题算好放在图例的视口上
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

finish(list(
  page = list(width_pt = W, height_pt = H),
  legend_align = legend_align,
  cells = cells,
  xlim = as.numeric(params$x$continuous_range %||% params$x.range),
  ylim = as.numeric(params$y$continuous_range %||% params$y.range),
  categories = as.list(categories),
  category_labels = as.list(as.character(sx$get_labels(sx$get_breaks()))),
  positions = as.list(positions),
  y_major = as.list(as.numeric(na.omit(params$y$get_breaks()))),
  y_minor = as.list(as.numeric(na.omit(params$y$get_breaks_minor()))),
  y_labels = as.list(as.character(params$y$get_labels()[!is.na(params$y$get_breaks())])),
  titles = titles,
  xlabel = labels$x %||% "",
  ylabel = labels$y %||% "",
  legend_key = if (length(levels_shown)) list(width = bp(el("legend.key.width") %||% el("legend.key.size")),
                                              height = bp(el("legend.key.height") %||% el("legend.key.size"))),
  levels = as.list(levels_shown),
  fills = as.list(vapply(fills, hex, "", USE.NAMES = FALSE)),
  bars = lapply(seq_len(nrow(data)), function(i) list(
    category = category_of[i], level = level_of[i], x = (data$xmin[i] + data$xmax[i]) / 2,
    width = data$xmax[i] - data$xmin[i], value = if (data$ymin[i] == 0) data$ymax[i] else data$ymin[i],
    fill = if (painted$fill[i] != data$fill[i]) hex(painted$fill[i]),
    edge = if (!is.na(painted$colour[i])) hex(painted$colour[i]),
    edge_width = if (!is.na(painted$colour[i])) stroke(painted$linewidth[i]))),
  background = if (blank(background)) NULL else hex(prop(background, "fill")),
  grid = list(x_major = grid_line("panel.grid.major.x"), y_major = grid_line("panel.grid.major.y"),
              x_minor = grid_line("panel.grid.minor.x"), y_minor = grid_line("panel.grid.minor.y")),
  ticks = list(x = ticks("x", "bottom"), y = ticks("y", "left")),
  border = edge("panel.border"),
  clip = !identical(bare$coordinates$clip, "off"),
  axis_line = list(x = edge("axis.line.x.bottom"), y = edge("axis.line.y.left")),
  text = list(tick_x = text("axis.text.x.bottom"), tick_y = text("axis.text.y.left"), title_x = text("axis.title.x.bottom"),
              title_y = text("axis.title.y.left"), legend = text("legend.text"), legend_title = text("legend.title")),
  versions = list(r = as.character(getRversion()), ggplot2 = as.character(packageVersion("ggplot2"))),
  inputs = tryCatch(inputs(), error = function(e) NULL)
))
