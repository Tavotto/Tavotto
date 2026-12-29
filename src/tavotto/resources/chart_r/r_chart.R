# 从以 print(p) 结尾的 ggplot2 脚本读图：theme 与 gtable 给尺寸和样式，按几何读取各层。
# 用法：Rscript r_chart.R <脚本> <输出目录> [宽in 高in]
# 输出 r.json 与 source.svg（R 自己画的那张，文字与图例色块的落点从它读）。
# 表达不了的图只写 {"refuse": {code, params}}，不近似画。
suppressPackageStartupMessages({library(ggplot2); library(grid); library(svglite); library(jsonlite)})
# 加载器只从随包的入口脚本目录取模块。脚本、输出位置、捕获的图与读取器同在私有环境里。
local({
  args <- commandArgs(trailingOnly = TRUE)
  script <- normalizePath(args[1])
  user <- new.env(parent = globalenv())
  home <- Sys.getenv("TAVOTTO_SCRIPT_DIR")
  pdf(NULL)
  out <- normalizePath(args[2])
  size <- if (length(args) > 3) as.numeric(args[3:4]) else c(5, 4)
  finish <- function(value) {
    writeLines(toJSON(value, auto_unbox = TRUE, digits = NA, null = "null"), file.path(out, "r.json"), useBytes = TRUE)
    quit(save = "no", status = 0)
  }
  refuse <- function(code, ...) finish(list(refuse = list(code = code, params = list(...))))
  need <- function(ok, code, ...) if (!isTRUE(ok)) refuse(code, ...)

  file <- sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)[1L])
  # Unix Rscript 把 --file 中的空格编码成 ~+~。
  if (.Platform$OS.type == "unix") file <- gsub("~+~", " ", file, fixed = TRUE)
  here <- dirname(normalizePath(file, mustWork = TRUE))
  for (part in c("inputs", "theme", "axes", "text", "legend", "bars", "ranges", "labels",
                 "layers", "lines", "chart_helpers")) {
    sys.source(file.path(here, paste0("r_", part, ".R")), envir = environment())
  }
  shown <- list()
  # 校验副本时，脚本可以放在别处，仍在原目录解析数据等相对路径。
  if (nzchar(home)) setwd(home)
  user$print <- function(x, ...) if (inherits(x, "ggplot")) shown[[length(shown) + 1L]] <<- x else base::print(x, ...)

  # ggplot2 排版时还会调用用户的刻度函数。脚本和读取器各用自己的环境，
  # 避免全局赋值互相覆盖。等 local 返回后再从顶层取 result，不增加调用栈，
  # 保留脚本、构建和绘制失败时的原报错参数。
  delayedAssign("result", {
    sys.source(script, user, chdir = !nzchar(home))
    need(length(shown) == 1L, "r_print_count", count = length(shown))
    p <- shown[[1L]]

    # 保留拒绝顺序：层数据、坐标轴、分组，再检查文字和图例。
    handlers <- layer_readers(p$layers)
    check_panel(p, handlers)
    # 分组取自去掉写回样式的图，逐个对象的实际样式取自原图。
    wrappers <- unlist(lapply(handlers, function(reader) reader$wrapper), use.names = FALSE)
    if (!is.null(attr(p, "tavotto_layers"))) wrappers <- c(wrappers, "tavotto_layers")
    bare <- p
    class(bare) <- setdiff(class(bare), wrappers)
    built <- ggplot_build(bare)
    painted <- if (any(wrappers %in% class(p))) ggplot_build(p) else built
    for (i in seq_along(handlers)) handlers[[i]]$check_data(built$data[[i]])
    scales <- axis_scales(built, handlers)
    layers <- read_layers(handlers, built, painted)
    check_guides(built, layers)
    el <- theme_reader(p)
    labels <- built$layout$coord$labels(built$plot$labels)
    check_labels(labels)
    check_ticks(scales$x, el)
    for (layer in layers) check_legend(p, labels, el, layer$guide)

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
    doubled <- measure_titles(p, el)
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
    axes <- axis_fields(params, scales, labels)
    layers <- lapply(layers, function(layer) layer$reader$locate(layer, axes))
    titles <- read_titles(labels, el, doubled)
    background <- panel_background(el)
    legend <- legend_layout(gt, cells)

    finish(c(
      list(page = list(width_pt = W, height_pt = H), legend_align = legend$align, cells = legend$cells),
      list(axes = axes, titles = titles, legend_key = legend_key(layers, el),
           layers = lapply(layers, layer_fields),
           helper_conflict = helper_conflict(user)),
      theme_fields(el, background, !identical(bare$coordinates$clip, "off")),
      list(versions = list(r = as.character(getRversion()), ggplot2 = as.character(packageVersion("ggplot2"))),
           inputs = tryCatch(inputs(script, home), error = function(e) NULL))
    ))
  }, eval.env = new.env(parent = environment()), assign.env = environment())
  environment()
})$result
