suppressPackageStartupMessages(library(ggplot2))
after <- function(file) {
  env <- new.env(parent=globalenv())
  pdf(NULL)
  source(file,local=env,encoding="UTF-8")
  invisible(dev.off())
  list(proof=env$proof, state=.Random.seed, following=list(sample(30,5),rnorm(4)))
}
for (k in commandArgs(TRUE)) {
  u <- after(file.path(k,"figure.R"))
  v <- after(file.path(k,"copy.R"))
  cat(basename(k), "proof null", is.null(u$proof), is.null(v$proof), "state", identical(u$state,v$state),"next draws",identical(u$following,v$following),"\n")
  stopifnot(identical(u$state,v$state),identical(u$following,v$following))
}
