# Evaluate only the fabricated scripts in this temp folder. Compare both preflight and independent redraw with actual printed dimensions.
suppressPackageStartupMessages(library(ggplot2))
root <- commandArgs(TRUE)[[1L]]
paths <- list.dirs(root,recursive=FALSE,full.names=TRUE)
stopifnot(length(paths)==12L)
collect <- function(folder) {
   input <- file.path(folder,"figure.R")
   info <- jsonlite::read_json(file.path(folder,"edits.json"),simplifyVector=FALSE)
   output <- file.path(folder,"source.svg")
   stopifnot(!file.exists(output))
   svglite::svglite(output,width=info$width,height=info$height)
   on.exit(invisible(dev.off()))
   env <- new.env(parent=globalenv())
   source(input,local=env,encoding="UTF-8")
   ext <- grDevices::pdf.options()
   expected <- unlist(info[c("width","height")],use.names=FALSE)
   stopifnot(identical(c(ext$width,ext$height),expected))
   stopifnot(isTRUE(all.equal(dev.size("in"),expected)))
   marks <- ggplot_build(env$p)$data
   cat(basename(folder),length(marks),'layers,',paste(vapply(marks,nrow,0L),collapse="+"),'rows\n')
}
for(folder in paths)collect(folder)
cat("all reference pictures complete\n")
