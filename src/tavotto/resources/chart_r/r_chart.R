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

# 先从入口脚本所在目录装入随包的模块。用户脚本和它的工作目录都不能决定模块从哪里读。
.chart <- local({
  file <- sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)[1L])
  # Unix Rscript 把 --file 中的空格编码成 ~+~。
  if (.Platform$OS.type == "unix") file <- gsub("~+~", " ", file, fixed = TRUE)
  here <- dirname(normalizePath(file, mustWork = TRUE))
  modules <- new.env(parent = globalenv())
  for (part in c("inputs", "theme", "axes", "text", "legend", "bars")) {
    sys.source(file.path(here, paste0("r_", part, ".R")), envir = modules)
  }
  modules
})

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

# 保留拒绝顺序：层数据、坐标轴、分组，再检查文字和图例。
need(length(p$layers) == 1L, "r_layer_count")
layer <- p$layers[[1L]]
fixed <- layer$aes_params$fill # a gradient arrives alone or wrapped in a list
need(!inherits(fixed, "GridPattern") && !(is.list(fixed) && any(vapply(fixed, inherits, TRUE, "GridPattern"))),
     "r_gradient_fill")
need(inherits(layer$geom, "GeomCol") || inherits(layer$geom, "GeomBar"), "r_not_bar")
.chart$check_bar(layer)
.chart$check_panel(p)
bare <- p
class(bare) <- setdiff(class(bare), "tavotto_bar")
built <- ggplot_build(bare)
data <- built$data[[1L]]
painted <- if (inherits(p, "tavotto_bar")) ggplot_build(p)$data[[1L]] else data
.chart$check_bar_data(data)
sx <- .chart$category_scale(built)
layer <- .chart$read_bars(data, painted, built$plot$scales)
.chart$check_guides(built)
el <- .chart$theme_reader(p)
labels <- built$plot$labels
.chart$check_labels(labels)
.chart$check_ticks(sx, el)
.chart$check_legend(p, labels, el, layer$guide)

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
doubled <- .chart$measure_titles(p, el)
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
layer <- .chart$locate_bars(layer, positions)
titles <- .chart$read_titles(labels, el, doubled)
background <- .chart$panel_background(el)
legend <- .chart$legend_layout(gt, cells)

# 旧 r.json 把单层字段平铺在顶层。只在输出边界展开，字段次序和 null 都保留。
finish(c(
  list(page = list(width_pt = W, height_pt = H), legend_align = legend$align, cells = legend$cells),
  .chart$axis_fields(params, sx, categories, positions),
  list(titles = titles, xlabel = labels$x %||% "", ylabel = labels$y %||% ""),
  .chart$legend_fields(layer$guide, el),
  .chart$bar_fields(layer),
  .chart$theme_fields(el, background, !identical(bare$coordinates$clip, "off")),
  list(versions = list(r = as.character(getRversion()), ggplot2 = as.character(packageVersion("ggplot2"))),
       inputs = tryCatch(.chart$inputs(script, home), error = function(e) NULL))
))
