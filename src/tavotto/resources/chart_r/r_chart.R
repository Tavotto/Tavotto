# 从 ggplot2 脚本的实际绘制中选图，再按几何读取各层。多图未选定时只返回 figures 清单。
# 用法：Rscript r_chart.R <脚本> <输出目录> [宽in 高in]
# 输出 r.json 与 source.svg（R 自己画的那张，文字与图例色块的落点从它读）。
# 表达不了的图只写 {"refuse": {code, params}}，不近似画。
suppressPackageStartupMessages({library(ggplot2); library(grid); library(svglite); library(jsonlite)})
# 加载器只从随包的入口脚本目录取模块。脚本、输出位置、捕获的图与读取器同在私有环境里。
local({
  args <- commandArgs(trailingOnly = TRUE)
  script <- normalizePath(args[1])
  home <- Sys.getenv("TAVOTTO_SCRIPT_DIR")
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
  for (part in c("inputs", "devices", "scripts", "theme", "axes", "text", "legend", "bars", "ranges",
                 "labels", "distributions", "layers", "lines", "segments", "bands", "rectangles", "layer_offsets", "jitter", "chart_helpers")) {
    sys.source(file.path(here, paste0("r_", part, ".R")), envir = environment())
  }
  delayedAssign("result", {
    # 只保留脚本实际抛出的报错。标准输出、警告和进程错误可能包含无关的用户数据。
    selected <- tryCatch(read_script(script, home, size), error = function(e) {
      if (rlang::cnd_inherits(e, "tavotto_jitter_rows")) refuse("r_jitter_rows_changed")
      finish(list(refuse = list(code = "r_script_failed", params = list()),
                  local_only = list(message = enc2utf8(conditionMessage(e)))))
    })
    p <- selected$plot
    size <- selected$size
    pdf(NULL)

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
    for (i in seq_along(handlers)) {
      reader <- handlers[[i]]
      reader$check_data(built$data[[i]])
      if (!is.null(reader$trained)) handlers[[i]] <- reader$trained(reader, built$data[[i]])
    }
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
    svg <- svgstring(width = size[1L], height = size[2L])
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
    guides <- draw_guides(gt, built$plot$guides$params, el, xs, ys, svg)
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
    invisible(dev.off())
    writeLines(tail(svg(), 1L), svg_file, useBytes = TRUE)

    finish(c(
      list(page = list(width_pt = W, height_pt = H), cells = cells, guides = guides),
      list(axes = axes, titles = titles,
           layers = lapply(layers, layer_fields)),
      theme_fields(el, background, !identical(bare$coordinates$clip, "off")),
      list(versions = list(r = as.character(getRversion()), ggplot2 = as.character(packageVersion("ggplot2"))),
           inputs = tryCatch(inputs(script, home), error = function(e) NULL))
    ))
  }, eval.env = new.env(parent = environment()), assign.env = environment())
  environment()
})$result
