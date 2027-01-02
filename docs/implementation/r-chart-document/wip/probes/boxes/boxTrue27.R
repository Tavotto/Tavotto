suppressPackageStartupMessages({library(ggplot2);library(svglite);library(jsonlite)})
a <- commandArgs(TRUE)
root <- normalizePath(a[1])
run <- function(key) {
  folder <- file.path(root,'references',key)
  stopifnot(dir.create(folder,showWarnings=FALSE))
  recipe <- file.path(root,'studies',key,'figure.R')
  specimen <- fromJSON(file.path(dirname(recipe),'spec.json'))
  env <- new.env(parent=globalenv())
  ref <- file.path(folder,'original.svg')
  svglite(ref,width=5,height=4)
  tryCatch(sys.source(recipe,envir=env,chdir=TRUE),finally=dev.off())
  writeLines(c(specimen$sha,unname(tools::md5sum(ref))),file.path(folder,'hashes'))
  data <- ggplot_build(env$fig)$data[[1]]
  is_x <- grepl('valuex',key,fixed=TRUE)
  flipped <- grepl('flip',key,fixed=TRUE)
  backwards <- grepl('reverse',key,fixed=TRUE)
  stopifnot(nrow(data)==2L, all(data$flipped_aes==is_x))
  if(is_x) data <- flip_data(data,TRUE)
  factor <- if (backwards) -1 else 1
  rows <- lapply(1:2, function(i) {
    box <- data[i,]
    limits <- factor*c(box$ymin,box$lower,box$middle,box$upper,box$ymax)
    dots <- factor*box$outliers[[1]]
    stopifnot(all(diff(limits)*factor>0), min(dots)<min(limits),max(dots)>max(limits))
    list(category=box$x,width=box$xmax-box$xmin,cap_width=(box$xmax-box$xmin)*.53,
         five=if(backwards) rev(limits) else limits,dots=dots)
  })
  write_json(list(horizontal=xor(is_x,flipped),reverse=backwards,rows=rows),file.path(folder,'reference.json'),auto_unbox=TRUE,digits=NA)
  cat(key,'reference ok\n')
}
invisible(lapply(readLines(file.path(root,'boxProbe27.txt')),run))
