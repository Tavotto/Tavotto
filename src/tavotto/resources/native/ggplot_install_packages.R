# Install CRAN packages into the user's own R package library (never the
# system library), then verify each one by loading it from there.
#
# Usage: Rscript --vanilla ggplot_install_packages.R <repo url> <pkg,pkg,...> [<library dir>]
# Package names are validated against the CRAN name pattern before they get
# here and are passed as data (argv), never spliced into R code.
# Output: "TAVOTTO_INSTALL\t<OK|FAIL>\t<package>" per package, or
# "TAVOTTO_ERROR\t<code>".

emit <- function(...) writeLines(paste0(...), stdout())

args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 2L) {
  emit("TAVOTTO_ERROR\tbad_arguments")
  quit(status = 3L)
}
repo <- args[[1L]]
packages <- strsplit(args[[2L]], ",", fixed = TRUE)[[1L]]
target <- if (length(args) >= 3L) args[[3L]] else ""
if (!nzchar(target)) {
  # R's own per-user library; R fills R_LIBS_USER in at startup.
  user <- strsplit(Sys.getenv("R_LIBS_USER"), .Platform$path.sep, fixed = TRUE)[[1L]]
  target <- if (length(user)) user[[1L]] else ""
}
if (!nzchar(target)) {
  emit("TAVOTTO_ERROR\tr_library_unavailable")
  quit(status = 3L)
}
dir.create(target, recursive = TRUE, showWarnings = FALSE)
if (!dir.exists(target)) {
  emit("TAVOTTO_ERROR\tr_library_unavailable")
  quit(status = 3L)
}
target <- normalizePath(target, winslash = "/", mustWork = TRUE)
.libPaths(c(target, .libPaths()))
options(timeout = max(300, getOption("timeout")))

try(utils::install.packages(packages, lib = target, repos = c(CRAN = repo), quiet = TRUE),
    silent = TRUE)
for (package in packages) {
  ok <- tryCatch(requireNamespace(package, lib.loc = target, quietly = TRUE),
                 error = function(error) FALSE)
  emit("TAVOTTO_INSTALL\t", if (isTRUE(ok)) "OK" else "FAIL", "\t", package)
}
