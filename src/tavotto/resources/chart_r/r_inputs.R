# 先完成选图，再按选中时的状态构建。未选中的图不必能由图表模型表达。
read_script <- function(script, home, size) {
  codec <- if (Sys.getenv("TAVOTTO_SCRIPT_ENCODING") == "GBK") "GBK" else "UTF-8-BOM"
  input <- file(script, open = "rt", encoding = codec)
  on.exit(close(input))
  code <- parse(text = readLines(input, warn = FALSE), keep.source = FALSE)
  old <- setwd(if (nzchar(home)) home else dirname(script))
  on.exit(setwd(old), add = TRUE)
  index <- Sys.getenv("TAVOTTO_SCRIPT_FIGURE")
  target <- if (nzchar(index)) as.integer(index) else 1L
  selected <- NULL
  positions <- jitter_recorder()
  on.exit(positions$close(), add = TRUE)
  coloured <- FALSE
  titles <- sizes <- list()
  capture <- function(i, x, requested) {
    title <- x$labels[["title"]]
    titles[[i]] <<- if (is.character(title) && length(title) == 1L && !is.na(title)) title else ""
    sizes[[i]] <<- requested
    if (i == target) {
      bg <- grDevices::col2rgb(graphics::par("bg"), alpha = TRUE)
      if (bg[4L] != 0L && !all(bg == 255L)) coloured <<- TRUE
    }
    if (i == target && is.null(selected)) {
      # 层、映射环境和默认样式可能在下一次绘制前原地改变。
      selected <<- unserialize(serialize(list(plot = x, theme = ggplot2::theme_get()), NULL))
      positions$arm()
    }
  }
  split <- tryCatch(run_script(code, capture = capture, size = size),
                    tavotto_unsupported_device = function(e) finish(list(unsupported_device = TRUE)))
  need(length(titles) > 0L, "r_print_count", count = 0L)
  if ((!nzchar(index) && length(titles) > 1L) || is.null(selected)) {
    finish(list(figures = lapply(seq_along(titles), function(i) {
      choice <- list(index = i, title = titles[[i]])
      if (split) {
        choice$width_in <- sizes[[i]][1L]
        choice$height_in <- sizes[[i]][2L]
      }
      choice
    })))
  }
  ggplot2::theme_set(selected$theme)
  if (coloured) {
    page <- theme_reader(selected$plot)("plot.background")
    need(!blank(page) && hex(prop(page, "fill")) != "none", "r_page_background")
  }
  list(plot = positions$freeze(selected$plot), size = sizes[[target]])
}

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
inputs <- function(script, home) {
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
