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
