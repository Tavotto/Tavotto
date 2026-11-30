# Find the ggplot objects a project R script creates, WITHOUT running it.
#
# Only parse() reads the file; no expression is ever evaluated. The answer is a
# static guess: top-level assignments whose right side builds a ggplot (a
# ggplot() call, or a name already known to hold one), plus whether the script
# prints / saves a plot (then ggplot2::last_plot() is the fallback).
#
# Usage: Rscript --vanilla ggplot_find_objects.R <script.R> [<library dir>]
# Output: one line "TAVOTTO_RESULT\t<json>" or "TAVOTTO_ERROR\t<code>\t<detail>".

emit <- function(...) {
  writeLines(enc2utf8(paste0(...)), stdout(), useBytes = TRUE)
}
fail <- function(code, detail = "") {
  emit("TAVOTTO_ERROR\t", code, "\t", detail)
  quit(status = 3L)
}

args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 1L) fail("bad_arguments")
if (length(args) >= 2L) {
  lib <- tryCatch(normalizePath(args[[2L]], winslash = "/", mustWork = TRUE),
                  error = function(error) NULL)
  if (is.null(lib)) fail("r_library_unavailable")
  .libPaths(c(lib, .libPaths()))
}
# jsonlite is the only runtime package this step needs, but a machine that
# lacks it usually lacks the others too: name them all, so one install fixes it.
wanted <- c("ggplot2", "svglite", "jsonlite")
missing <- wanted[!vapply(wanted, requireNamespace, logical(1L), quietly = TRUE)]
if ("jsonlite" %in% missing) fail("r_packages_missing", paste(missing, collapse = ", "))

exprs <- tryCatch(parse(file = args[[1L]], keep.source = TRUE, encoding = "UTF-8"),
                  error = function(error) NULL)
if (is.null(exprs)) fail("r_script_unparsable")
refs <- attr(exprs, "srcref")

is_empty_arg <- function(x) identical(x, quote(expr = ))
callee <- function(e) {
  head <- e[[1L]]
  if (is.symbol(head)) return(as.character(head))
  if (is.call(head) && length(head) == 3L && is.symbol(head[[1L]]) &&
      as.character(head[[1L]]) %in% c("::", ":::")) {
    return(as.character(head[[3L]])[[1L]])
  }
  ""
}
# Does this expression build or carry a ggplot? Function definitions and
# member access (p$data, p[[1]]) do not count.
mentions <- function(e, known) {
  if (is.symbol(e)) return(as.character(e) %in% known)
  if (!is.call(e)) return(FALSE)
  name <- callee(e)
  if (identical(name, "ggplot")) return(TRUE)
  if (name %in% c("function", "$", "@", "[[", "[", "quote", "~")) return(FALSE)
  parts <- as.list(e)
  for (i in seq_along(parts)) {
    if (is_empty_arg(parts[[i]])) next
    if (mentions(parts[[i]], known)) return(TRUE)
  }
  FALSE
}
shows_plot <- function(e, known) {
  if (is.symbol(e)) return(as.character(e) %in% known)
  if (!is.call(e)) return(FALSE)
  identical(callee(e), "ggsave") || mentions(e, known)
}

known <- character()
found <- list()
printed <- FALSE
for (i in seq_along(exprs)) {
  e <- exprs[[i]]
  line <- if (!is.null(refs)) as.integer(refs[[i]][[1L]]) else 0L
  step <- tryCatch({
    if (is.call(e) && length(e) == 3L && callee(e) %in% c("<-", "=", "<<-")) {
      target <- e[[2L]]
      name <- if (is.symbol(target)) as.character(target)
              else if (is.character(target) && length(target) == 1L) target
      if (!is.null(name) && mentions(e[[3L]], known)) {
        known <- union(known, name)
        if (!(name %in% vapply(found, function(f) f$name, ""))) {
          found[[length(found) + 1L]] <- list(name = name, line = line)
        }
      }
      NULL
    } else if (shows_plot(e, known)) {
      printed <- TRUE
    }
  }, error = function(error) NULL)
}
emit("TAVOTTO_RESULT\t",
     jsonlite::toJSON(list(objects = found, printed = printed), auto_unbox = TRUE))
