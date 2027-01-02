args <- commandArgs(TRUE)
suppressPackageStartupMessages(library(ggplot2))
draw <- utils::getS3method("print", "ggplot2::ggplot", envir=asNamespace("base"))
printed <- list()
observe <- function(x, ...) {
  printed[[length(printed)+1L]] <<- x
  draw(x, ...)
}
registerS3method("print", "ggplot2::ggplot", observe, envir=asNamespace("base"))
pdf(NULL)
source(args[1], local=new.env(parent=globalenv()), encoding="UTF-8")
invisible(dev.off())
stopifnot(length(printed)==1L)
svglite::svglite(args[2],width=5,height=4)
draw(printed[[1L]])
invisible(dev.off())
b <- ggplot_build(printed[[1]])$data
dates <- as.numeric(as.Date(c("2023-12-31","2024-02-29","2024-04-30")))
stopifnot(all(b[[1]]$x == dates[c(2,3,2,1,1,3)]), all(b[[1]]$colour == "#243148"))
if (args[3]=="changed"){
  stopifnot(identical(which(b[[1]]$fill=="#773363"),1L),
    all(b[[2]]$x == replace(dates,2,dates[2]+.875)),
    all(b[[2]]$y == c(9,11.98,12)),
    identical(which(b[[2]]$colour=="#983531"),2L))
} else {
  stopifnot(!any(b[[1]]$fill=="#773363"), all(b[[2]]$x==dates),
            all(b[[2]]$y == c(9,12,12)))
}
print(b[[1]][c("x","y","fill","colour")])
print(b[[2]][c("x","y","size","label","colour")])
