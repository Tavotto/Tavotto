# Independent real ggplot2 and svglite device. Synthetic fixtures only.
suppressPackageStartupMessages({library(ggplot2); library(svglite); library(jsonlite)})
args <- commandArgs(TRUE)
source_root <- normalizePath(args[[1]])
destination <- normalizePath(args[[2]])
keys <- list.files(source_root, pattern="^spec[.]json$", recursive=TRUE, full.names=TRUE)
bad <- character()
drawn <- 0L
for (metadata in keys) {
    spec <- fromJSON(metadata)
    id <- paste(spec$task, spec$name, sep="/")
    if (length(args)>2 && !(id %in% args[-(1:2)])) next
    drawn <- drawn + 1L
    target <- file.path(destination, id)
    dir.create(target, showWarnings=FALSE, recursive=TRUE)
    file <- file.path(target,"original.svg")
    size <- if (is.null(spec$size)) c(5,4) else spec$size
    code <- file.path(dirname(metadata),"figure.R")
    saved <- options()
    svglite(file,width=size[1],height=size[2])
    ok <- tryCatch({
        user <- new.env(parent=globalenv())
        sys.source(code,envir=user,chdir=TRUE)
        stopifnot(inherits(user$fig,"ggplot"))
        TRUE
    },error=function(e) {
        cat(id,"synthetic example failed",conditionMessage(e),"\n")
        FALSE
    },finally={invisible(dev.off());options(saved)})
    if (!ok) bad <- c(bad,id) else {
        digest <- unname(tools::md5sum(file))
        writeLines(c(spec$sha,digest),file.path(target,"hashes"))
        cat(id,"OK\n")
    }
}
cat(drawn,"prepared,",length(bad),"failed\n")
if (length(bad)) quit(save="no",status=1)
