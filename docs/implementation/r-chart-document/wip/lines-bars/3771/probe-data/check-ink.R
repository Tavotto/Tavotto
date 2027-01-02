suppressPackageStartupMessages(library(ggplot2))
need <- function(condition, code, ...) if (!isTRUE(condition)) stop(code)
source("src/tavotto/resources/chart_r/r_lines.R")
source("src/tavotto/resources/chart_r/r_layer_helpers.R")
source("src/tavotto/resources/chart_r/r_layer_lines.R")
d <- data.frame(x=1:4, y=c(3,4,2,-1), ink=c("red","#FF0000","#34788880","#34788880"))
p <- ggplot(d,aes(x,y,group=1)) + geom_point(aes(colour=I(ink)), shape=21, size=3)
b <- ggplot_build(p)
item <- b$plot$layers[[1]]
guide <- function(painted) {
  layer <- read_trace(b$data[[1]], painted, b$plot$scales$get_scales, item)
  trace_guide(layer, item, b$plot$scales$get_scales, b$plot$guides$params, identity)
}
raw <- guide(b$data[[1]])
dput(raw$guide$groups)
stopifnot(identical(raw$data$.level, c(1L,1L,2L,2L)), "markerfacecolor" %in% unlist(raw$guide$groups[[1]]$links))
q <- tavotto_trace(p,layer=1L,groups=1L,key=NULL,property="fill",value="#0A394E",solid_fill=FALSE)
points <- ggplot_build(q)$data[[1]]
dput(points$fill)
stopifnot(all(points$fill == c("#0A394E","#0A394E","#0A394E80","#0A394E80")))
stopifnot(all(points$colour == c("red","#FF0000","#34788880","#34788880")))
next_layer <- guide(points)
stopifnot(identical(raw$guide$groups,next_layer$guide$groups))
print("Ink check passed")
