# Prepended to R's system profile in the copy that Windows replays run from.
# AppContainer can open staged files but cannot query their DOS volume name.
# R's non-strict native normalizer still resolves the absolute spelling.
normalizePath <- local({
  native <- normalizePath
  slash <- function(path) chartr("\\", "/", path)
  # The disposable workspace, and the read-only runtime when it is shared.
  roots <- tolower(slash(Sys.getenv(c("TAVOTTO_R_REPLAY_ROOT", "TAVOTTO_R_RUNTIME_ROOT"))))
  roots <- roots[nzchar(roots)]
  inside <- function(path) {
    Reduce(`|`, lapply(roots, function(root) path == root | startsWith(path, paste0(root, "/"))))
  }

  function(path, winslash = "\\", mustWork = NA) {
    if (!length(roots) || identical(mustWork, FALSE)) return(native(path, winslash, mustWork))
    absolute <- native(path, winslash, mustWork = FALSE)
    candidate <- tolower(slash(absolute))
    # Only accept an existing path inside one of these protected folders.
    # All other paths retain R's normal errors and warning semantics.
    if (all(!is.na(candidate) & inside(candidate)) &&
        all(file.exists(absolute))) return(absolute)
    native(path, winslash, mustWork)
  }
})
