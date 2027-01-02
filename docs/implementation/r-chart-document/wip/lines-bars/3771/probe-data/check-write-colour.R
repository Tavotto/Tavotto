suppressPackageStartupMessages(library(ggplot2))
source("src/tavotto/resources/chart_r/r_layer_helpers.R")
source("src/tavotto/resources/chart_r/r_layer_lines.R")
d <- data.frame(x=1:5, y=c(2,-6,5,3,4), ink=c("#568721","#275AA1","#568721","#275AA180","#275AA172"))
p <- ggplot(d, aes(x,y,group=1)) + geom_point(aes(colour=I(ink)))
a <- tavotto_trace(p, layer=1L, groups=1L, key=NULL, property="colour", value="#802416", solid_fill=TRUE, rows=3L)
points <- ggplot_build(a)$data[[1]]
stopifnot(identical(which(points$colour == "#802416"), 3L))
b <- tavotto_trace(a, layer=1L, groups=1L, key=NULL, property="colour", value="#538114", solid_fill=TRUE, rows=c(1L,4L,5L))
points <- ggplot_build(b)$data[[1]]
stopifnot(all(points$colour == c("#538114","#275AA1","#802416","#53811480","#53811472")))
print(as.character(points$colour))
