# 从以 print(p) 结尾的 ggplot2 脚本读出柱图：theme 与 gtable 给尺寸和样式，层数据给柱。
# 用法：Rscript r_chart.R <脚本> <输出目录> [宽in 高in]
# 输出 r.json 与 source.svg（R 自己画的那张，文字与图例色块的落点从它读）。
# 表达不了的图只写 {"refuse": 原因}，不近似画。
suppressPackageStartupMessages({library(ggplot2); library(grid); library(svglite); library(jsonlite)})
args <- commandArgs(trailingOnly = TRUE)
script <- normalizePath(args[1])
out <- normalizePath(args[2])
size <- if (length(args) > 3) as.numeric(args[3:4]) else c(5, 4)

finish <- function(value) {
  writeLines(toJSON(value, auto_unbox = TRUE, digits = NA, null = "null"), file.path(out, "r.json"), useBytes = TRUE)
  quit(save = "no", status = 0)
}
refuse <- function(...) finish(list(refuse = paste0(...)))
need <- function(ok, ...) if (!isTRUE(ok)) refuse(...)

shown <- list()
user <- new.env(parent = globalenv())
user$print <- function(x, ...) if (inherits(x, "ggplot")) shown[[length(shown) + 1L]] <<- x else base::print(x, ...)
pdf(NULL)
# 校验写好的副本时脚本在别处，工作目录仍要是原脚本所在目录
home <- Sys.getenv("TAVOTTO_SCRIPT_DIR")
if (nzchar(home)) setwd(home)
sys.source(script, user, chdir = !nzchar(home))
need(length(shown) == 1L, "脚本需要恰好 print 一张 ggplot 图，实际 ", length(shown), " 张")
p <- shown[[1L]]

# ---- 能表达的范围 ------------------------------------------------------------
need(length(p$layers) == 1L, "暂只支持单层柱图")
layer <- p$layers[[1L]]
need(inherits(layer$geom, "GeomCol") || inherits(layer$geom, "GeomBar"), "暂只支持柱图")
need(class(layer$position)[1L] %in% c("PositionDodge", "PositionDodge2", "PositionIdentity", "PositionStack"), "暂不支持这种柱位置调整")
need(inherits(p$facet, "FacetNull"), "暂不支持分面图")
need(identical(class(p$coordinates)[1L], "CoordCartesian"), "暂不支持这种坐标系")
# 本工具写过单根改色的脚本：分组和能力判断按改色前的图，改过的颜色逐根报出来
bare <- p
class(bare) <- setdiff(class(bare), "tavotto_bar")
built <- ggplot_build(bare)
data <- built$data[[1L]]
painted <- if (inherits(p, "tavotto_bar")) ggplot_build(p)$data[[1L]] else data
need(nrow(data) > 0L && !anyNA(data[c("xmin", "xmax", "ymin", "ymax", "fill")]), "数据里有缺失值")
sx <- built$layout$panel_scales_x[[1L]]
sy <- built$layout$panel_scales_y[[1L]]
need(sx$is_discrete(), "暂只支持类别横轴")
need(!sy$is_discrete() && identical(sy$get_transformation()$name, "identity"), "纵轴只支持线性刻度")
need(is.null(sx$secondary.axis) || inherits(sx$secondary.axis, "waiver"), "暂不支持副坐标轴")
need(is.null(sy$secondary.axis) || inherits(sy$secondary.axis, "waiver"), "暂不支持副坐标轴")
need(all(data$ymin == 0 | data$ymax == 0), "暂不支持堆叠柱")
need(all(is.na(data$alpha) | data$alpha == 1), "暂不支持半透明柱")
need(all(is.na(data$colour)), "暂不支持带描边的柱")

fill_scale <- built$plot$scales$get_scales("fill")
levels_shown <- if (is.null(fill_scale)) character(0) else as.character(fill_scale$get_limits())
if (length(levels_shown)) {
  need(fill_scale$is_discrete(), "暂不支持连续色条")
  fills <- fill_scale$map(fill_scale$get_limits())
  need(!anyDuplicated(fills), "有两组取值用了同一种颜色，认不准柱子")
  level_of <- match(data$fill, fills)
  need(!anyNA(level_of), "有柱子的颜色不在图例里")
  need(identical(as.character(fill_scale$get_breaks()), levels_shown),
       "暂不支持只显示部分图例项或另排图例顺序")
} else {
  need(length(unique(data$fill)) == 1L, "暂只支持单色或按图例分组的柱图")
  fills <- data$fill[1L]
  level_of <- rep(1L, nrow(data))
}
others <- setdiff(names(Filter(function(s) !is.null(s), list(colour = built$plot$scales$get_scales("colour"),
  alpha = built$plot$scales$get_scales("alpha"), linetype = built$plot$scales$get_scales("linetype"),
  linewidth = built$plot$scales$get_scales("linewidth")))), character(0))
need(!length(others), "暂不支持多个图例")

theme <- ggplot2:::complete_theme(p$theme)
el <- function(name) calc_element(name, theme)
blank <- function(e) is.null(e) || inherits(e, "element_blank") || inherits(e, "ggplot2::element_blank")
prop <- function(e, name) if (isS4(e) || inherits(e, "S7_object")) S7::prop(e, name) else e[[name]]
labels <- built$plot$labels
for (name in c("title", "subtitle", "caption", "tag")) need(is.null(labels[[name]]), "暂不支持图标题、说明和编号")
for (name in c("x", "y")) need(is.null(labels[[name]]) || is.character(labels[[name]]), "暂不支持公式文字")
need(is.character(sx$get_labels()), "暂不支持公式刻度字")
for (name in c("axis.text.x.bottom", "axis.text.y.left")) {
  e <- el(name)
  need(!blank(e), "暂不支持隐藏刻度字")
  need((prop(e, "angle") %||% 0) == 0, "暂不支持旋转的刻度字")
  need((prop(e, "face") %||% "plain") == "plain", "暂不支持粗体或斜体刻度字")
}
if (length(levels_shown)) {
  need((el("legend.position") %||% "right") == "right", "暂只支持右侧图例")
  shown_labels <- fill_scale$get_labels(fill_scale$get_breaks())
  need(!is.language(shown_labels) && !any(vapply(shown_labels, is.language, TRUE)), "暂不支持公式图例文字")
  need(!any(vapply(list(fill_scale$name, labels$fill, p$guides$guides$fill$params$title), is.language, TRUE)),
       "暂不支持公式图例标题")
  title_text <- el("legend.title")
  need(blank(title_text) || (prop(title_text, "hjust") %||% 0) == 0, "暂只支持左对齐的图例标题")
  need((el("legend.title.position") %||% "top") == "top" && (p$guides$guides$fill$params$title.position %||% "top") == "top",
       "暂只支持放在图例上方的图例标题")
}

hex <- function(colour) {
  if (is.null(colour) || is.na(colour)) return("none")
  rgb <- col2rgb(colour, alpha = TRUE)
  need(rgb[4L] %in% c(0L, 255L), "暂不支持半透明颜色")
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
need(!isTRUE(gt$respect), "暂不支持固定纵横比")
spans <- function(units, total, convert) {
  null <- unitType(units) == "null"
  fixed <- vapply(seq_along(units), function(i) if (null[i]) 0 else convert(units[i], "bigpts", valueOnly = TRUE), 0)
  share <- ifelse(null, as.numeric(units), 0)
  if (sum(share) > 0) fixed <- fixed + share / sum(share) * (total - sum(fixed))
  c(0, cumsum(fixed))
}
xs <- spans(gt$widths, W, convertWidth)
ys <- spans(gt$heights, H, convertHeight)
grid.newpage()
grid.draw(gt)
invisible(dev.off())
cell <- function(pattern) {
  i <- which(grepl(pattern, gt$layout$name) & !vapply(gt$grobs, inherits, TRUE, "zeroGrob"))
  if (length(i) != 1L) return(NULL)
  l <- gt$layout[i, ]
  list(x0 = xs[l$l], x1 = xs[l$r + 1L], y0 = ys[l$t], y1 = ys[l$b + 1L])
}
cells <- list(panel = cell("^panel"), xlab = cell("^xlab-b"), ylab = cell("^ylab-l"), axis_x = cell("^axis-b"),
              axis_y = cell("^axis-l"), legend = cell("^guide-box-right|^guide-box$"))
need(!is.null(cells$panel) && !is.null(cells$axis_x) && !is.null(cells$axis_y), "图的版面认不出来")

params <- built$layout$panel_params[[1L]]
positions <- as.numeric(sx$map(sx$get_limits()))
categories <- as.character(sx$get_limits())
category_of <- match(round((data$xmin + data$xmax) / 2), positions)
need(!anyNA(category_of), "有柱子对不上类别")
need(!anyDuplicated(paste(category_of, level_of)), "同一类别同一组有多根柱，认不准")

grid_line <- function(name) {
  e <- el(name)
  if (blank(e)) return(NULL)
  need(prop(e, "linetype") %in% list(1, "solid"), "暂不支持虚线网格")
  list(visible = TRUE, color = hex(prop(e, "colour")), linestyle = "-", linewidth = stroke(prop(e, "linewidth")))
}
ticks <- function(dim, side) {
  line <- el(sprintf("axis.ticks.%s.%s", dim, side))
  if (blank(line)) return(NULL)
  list(color = hex(prop(line, "colour")), width = stroke(prop(line, "linewidth")),
       length = bp(el(sprintf("axis.ticks.length.%s.%s", dim, side))))
}
text <- function(name) {
  e <- el(name)
  if (blank(e)) return(NULL)
  list(size = prop(e, "size"), color = hex(prop(e, "colour")))
}
edge <- function(name) {
  e <- el(name)
  if (blank(e)) return(NULL)
  list(color = hex(prop(e, "colour")), width = stroke(prop(e, "linewidth")))
}
background <- el("panel.background")
page <- el("plot.background")
need(blank(page) || hex(prop(page, "fill")) %in% c("#FFFFFF", "none"), "暂不支持有底色的页面")

finish(list(
  page = list(width_pt = W, height_pt = H),
  cells = cells,
  xlim = as.numeric(params$x$continuous_range %||% params$x.range),
  ylim = as.numeric(params$y$continuous_range %||% params$y.range),
  categories = as.list(categories),
  category_labels = as.list(as.character(sx$get_labels(sx$get_breaks()))),
  positions = as.list(positions),
  y_major = as.list(as.numeric(na.omit(params$y$get_breaks()))),
  y_minor = as.list(as.numeric(na.omit(params$y$get_breaks_minor()))),
  y_labels = as.list(as.character(params$y$get_labels()[!is.na(params$y$get_breaks())])),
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
  axis_line = list(x = edge("axis.line.x.bottom"), y = edge("axis.line.y.left")),
  text = list(tick_x = text("axis.text.x.bottom"), tick_y = text("axis.text.y.left"), title_x = text("axis.title.x.bottom"),
              title_y = text("axis.title.y.left"), legend = text("legend.text"), legend_title = text("legend.title")),
  versions = list(r = as.character(getRversion()), ggplot2 = as.character(packageVersion("ggplot2")))
))
