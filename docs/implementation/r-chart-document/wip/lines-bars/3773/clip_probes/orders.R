suppressPackageStartupMessages(library(ggplot2))
args <- commandArgs(trailingOnly=TRUE)
path <- args[1]
v <- as.character(packageVersion("ggplot2"))
stopifnot(v==args[2])
source_script <- readLines(file.path(path,"copy.R"),warn=FALSE,encoding="UTF-8")
calls <- grep("^\\.plot <- tavotto_label\\(",source_script)
stopifnot(length(calls)==4L)
permute <- function(I) {
  if(length(I)==1L) return(matrix(I,nrow=1))
  do.call(rbind,lapply(I,function(i)cbind(i,permute(setdiff(I,i)))))
}
orderings <- permute(1:4)
stopifnot(nrow(orderings)==24L,nrow(unique(orderings))==24L)
source_by_order <- function(order) {
  e <- new.env(parent=globalenv())
  lines <- source_script
  lines[calls] <- source_script[calls[order]]
  path <- tempfile(fileext=".svg")
  svglite::svglite(path,width=5,height=4)
  eval(parse(text=lines,encoding="UTF-8"),envir=e)
  invisible(dev.off())
  rows <- ggplot_build(e$p)$data[[2]]
  stopifnot(identical(rows$label,c("A","Longer",NA,"A")),
            all(rows$angle==c(33,-41,33,33)), all(rows$size==c(11,18,11,11)),
            all(rows$x==c(1,2.55,3,4)), all(rows$y==c(3,4.25,2,4)),
            grDevices::dev.cur()==1L)
  bytes <- readBin(path, "raw", n=file.info(path)$size)
  unlink(path)
  list(data=rows,svg=bytes)
}
base <- source_by_order(orderings[1,])
for (i in 2:24) {
  other <- source_by_order(orderings[i,])
  stopifnot(identical(other$svg,base$svg), identical(other$data,base$data))
}
redrawn <- file.path(path,"redrawn.svg")
original <- readBin(redrawn,"raw",n=file.info(redrawn)$size)
cat(v,24,"orderings; built label data identical; SVG identical",length(base$svg),"bytes, equal to saved replay",identical(base$svg,original),"\n")
if (v=="4.0.5") stopifnot(identical(base$svg,original))
