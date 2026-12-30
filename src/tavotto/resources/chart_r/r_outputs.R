# 能定位副本时用它的实际文件名和位置。控制台粘贴或 eval 没有来源时用保存名和当前目录。
copy_outputs <- function(id, filename) {
  own_file <- function(path) {
    if (!is.character(path) || length(path) != 1L || is.na(path) || !nzchar(path) ||
        !utils::file_test("-f", path)) return(FALSE)
    # --file 也可能是调用 eval 的另一个脚本。核实它包含本份副本的标记。
    tryCatch(any(grepl(id, readLines(path, warn = FALSE), fixed = TRUE, useBytes = TRUE)),
             error = function(e) FALSE)
  }
  locate <- function() {
    for (i in rev(seq_len(sys.nframe()))) {
      fn <- sys.function(i)
      frame <- sys.frame(i)
      if (identical(fn, base::source)) file <- frame$ofile
      else if (identical(fn, base::sys.source)) file <- frame$file
      else next
      if (!is.character(file)) next
      if (!is.null(frame$owd) && !grepl("^(/|~|[A-Za-z]:|\\\\)", file))
        file <- file.path(frame$owd, file)
      if (own_file(file)) return(normalizePath(file, winslash = "/"))
    }
    file <- sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)[1L])
    if (.Platform$OS.type == "unix") file <- gsub("~+~", " ", file, fixed = TRUE)
    if (own_file(file)) return(normalizePath(file, winslash = "/"))
    file.path(getwd(), filename)
  }
  file <- locate()
  base <- paste0(tools::file_path_sans_ext(file), "_figures")
  linked <- function(paths) {
    links <- Sys.readlink(paths)
    any(!is.na(links) & nzchar(links))
  }
  replace <- function(from, to) {
    temp <- tempfile(tmpdir = dirname(to))
    on.exit(unlink(temp, expand = FALSE))
    stopifnot(file.copy(from, temp), file.rename(temp, to))
  }
  publish <- function(staging, paths) {
    inputs <- list.files(staging, full.names = TRUE, recursive = TRUE, all.files = TRUE)
    if (!length(inputs)) return()
    names <- basename(inputs)
    repeat_name <- duplicated(tolower(names))
    names[repeat_name] <- file.path(basename(dirname(inputs[repeat_name])), names[repeat_name])
    signature <- function(files) paste(unname(tools::md5sum(files)), names)
    # 目录里要有本份副本的标记，替换的文件还要与上次发布时相同。
    n <- 0L
    repeat {
      n <- n + 1L
      dir <- if (n == 1L) base else paste0(base, n)
      targets <- file.path(dir, names)
      marker <- file.path(dir, paste0(".tavotto-", id))
      if (any(dirname(targets) %in% paths) || linked(c(dir, dirname(targets), targets, marker))) next
      if (!file.exists(dir)) {
        stopifnot(dir.create(dir))
        break
      }
      if (!file.exists(marker) || any(dir.exists(targets))) next
      prior <- readLines(marker, warn = FALSE, encoding = "UTF-8")
      if (all(signature(targets)[file.exists(targets)] %in% prior)) break
    }
    for (folder in unique(dirname(targets))) if (!dir.exists(folder)) stopifnot(dir.create(folder))
    for (i in seq_along(inputs)) replace(inputs[i], targets[i])
    record <- tempfile()
    writeLines(enc2utf8(signature(inputs)), record, useBytes = TRUE)
    replace(record, marker)
  }
  list(home = dirname(file), publish = publish)
}
