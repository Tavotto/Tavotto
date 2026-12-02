# Describe the selected R for AI repair (ADR 0221 section 12): version, package
# type, library paths, the target package library and whether it is writable,
# which of the given packages are present, and whether a Cairo PDF device can
# be used. Runs no user code and installs nothing.
#
# Usage: Rscript --vanilla r_environment_probe.R <read|selftest> <pkg,pkg,...> <scratch dir> [<library dir>]
#   read:     packages are looked up with find.package() (nothing is loaded);
#             Cairo is reported from capabilities() only.
#   selftest: every package is loaded with loadNamespace() and a Cairo PDF
#             device is opened on a file in <scratch dir>, then closed.
# Output: tab-separated lines tagged TAVOTTO_*; one value per line.

emit <- function(...) writeLines(paste0(...), stdout())
clean <- function(text) gsub("[\t\r\n]+", " ", substr(paste(text, collapse = " "), 1L, 300L))

args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 3L || !args[[1L]] %in% c("read", "selftest")) {
  emit("TAVOTTO_ERROR\tbad_arguments")
  quit(status = 3L)
}
mode <- args[[1L]]
packages <- Filter(nzchar, strsplit(args[[2L]], ",", fixed = TRUE)[[1L]])
scratch <- args[[3L]]
target <- if (length(args) >= 4L) args[[4L]] else ""

emit("TAVOTTO_R_VERSION\t", R.version$major, ".", R.version$minor)
emit("TAVOTTO_PKG_TYPE\t", getOption("pkgType"))
emit("TAVOTTO_PLATFORM\t", R.version$platform)
for (path in .libPaths()) emit("TAVOTTO_LIB_PATH\t", normalizePath(path, winslash = "/", mustWork = FALSE))

if (!nzchar(target)) {
  user <- strsplit(Sys.getenv("R_LIBS_USER"), .Platform$path.sep, fixed = TRUE)[[1L]]
  target <- if (length(user)) user[[1L]] else ""
}
if (nzchar(target)) {
  target <- normalizePath(target, winslash = "/", mustWork = FALSE)
  emit("TAVOTTO_TARGET\t", target)
  exists <- dir.exists(target)
  emit("TAVOTTO_TARGET_EXISTS\t", if (exists) "yes" else "no")
  emit("TAVOTTO_TARGET_WRITABLE\t", if (exists && file.access(target, 2L) == 0L) "yes" else "no")
  if (exists) {
    locks <- list.files(target, pattern = "^00LOCK", all.files = TRUE, include.dirs = TRUE)
    for (lock in head(locks, 20L)) emit("TAVOTTO_LOCK\t", lock)
  }
} else {
  emit("TAVOTTO_TARGET_EXISTS\tunknown")
}
lib <- unique(c(if (nzchar(target)) target, .libPaths()))

for (package in packages) {
  if (mode == "read") {
    found <- length(find.package(package, lib.loc = lib, quiet = TRUE)) > 0L
    emit("TAVOTTO_PACKAGE\t", if (found) "OK" else "MISSING", "\t", package)
  } else {
    message <- ""
    # loadNamespace 而不是 requireNamespace：后者把加载错误（缺依赖、版本不合、动态库）吞掉只回 FALSE
    loaded <- tryCatch(
      suppressPackageStartupMessages({
        loadNamespace(package, lib.loc = lib)
        TRUE
      }),
      error = function(error) {
        message <<- conditionMessage(error)
        FALSE
      }
    )
    emit("TAVOTTO_PACKAGE\t", if (isTRUE(loaded)) "OK" else "FAIL", "\t", package, "\t", clean(message))
  }
}

cairo <- isTRUE(capabilities("cairo"))
if (mode == "read" || !cairo) {
  emit("TAVOTTO_CAIRO\t", if (cairo) "AVAILABLE" else "UNAVAILABLE")
} else {
  probe <- file.path(scratch, "tavotto-cairo-check.pdf")
  before <- grDevices::dev.cur()
  notes <- character()
  opened <- tryCatch({
    withCallingHandlers(
      grDevices::cairo_pdf(filename = probe, width = 1, height = 1),
      warning = function(warning) notes <<- c(notes, conditionMessage(warning))
    )
    !identical(before, grDevices::dev.cur())
  }, error = function(error) {
    notes <<- c(notes, conditionMessage(error))
    FALSE
  })
  if (opened) grDevices::dev.off()
  unlink(probe)
  emit("TAVOTTO_CAIRO\t", if (opened) "OK" else "FAIL", "\t", clean(notes))
}
emit("TAVOTTO_DONE\t", mode)
