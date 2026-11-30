# Report where the user's package library is and which of the given packages
# can be loaded from it. Used after an install was killed on timeout, to tell
# what actually got installed. Reads nothing but the library; installs nothing.
#
# Usage: Rscript --vanilla ggplot_check_packages.R <pkg,pkg,...> [<library dir>]
# Output: "TAVOTTO_TARGET\t<library dir>", then "TAVOTTO_INSTALL\t<OK|FAIL>\t<package>"
# per package, or "TAVOTTO_ERROR\t<code>".

emit <- function(...) writeLines(paste0(...), stdout())

args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 1L) {
  emit("TAVOTTO_ERROR\tbad_arguments")
  quit(status = 3L)
}
packages <- Filter(nzchar, strsplit(args[[1L]], ",", fixed = TRUE)[[1L]])
target <- if (length(args) >= 2L) args[[2L]] else ""
if (!nzchar(target)) {
  user <- strsplit(Sys.getenv("R_LIBS_USER"), .Platform$path.sep, fixed = TRUE)[[1L]]
  target <- if (length(user)) user[[1L]] else ""
}
if (!nzchar(target)) {
  emit("TAVOTTO_ERROR\tr_library_unavailable")
  quit(status = 3L)
}
target <- normalizePath(target, winslash = "/", mustWork = FALSE)
emit("TAVOTTO_TARGET\t", target)
for (package in packages) {
  ok <- dir.exists(target) && tryCatch(
    requireNamespace(package, lib.loc = target, quietly = TRUE),
    error = function(error) FALSE
  )
  emit("TAVOTTO_INSTALL\t", if (isTRUE(ok)) "OK" else "FAIL", "\t", package)
}
