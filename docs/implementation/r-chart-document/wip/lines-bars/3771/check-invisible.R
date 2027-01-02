suppressPackageStartupMessages(library(ggplot2))
source("src/tavotto/resources/chart_r/r_layer_helpers.R")
source("src/tavotto/resources/chart_r/r_layer_lines.R")
p <- ggplot(data.frame(x=1:10,y=1:10),aes(x,y)) +
    geom_point(shape=rep(21:25,2),stroke=rep(c(0,1),each=5),fill=NA,colour="#2B668880",size=3)
d <- ggplot_build(p)$data[[1L]]
updated <- tavotto_trace(p,1L,unique(d$group),NULL,"fill","#164281",FALSE)
points <- ggplot_build(updated)$data[[1L]]
print(points[,c("shape","stroke","colour","fill")])
stopifnot(all(points$fill[1:5]=="#16428100"), all(points$fill[6:10]=="#16428180"))
stopifnot(all(d$colour==points$colour), all(is.na(d$fill)))
# Exercise the all-empty selection in its own call too.
only <- tavotto_trace(p,1L,unique(d$group),NULL,"fill","#164281",FALSE,rows=1:5)
again <- ggplot_build(only)$data[[1L]]
stopifnot(all(again$fill[1:5]=="#16428100"), all(is.na(again$fill[6:10])))
cat('OK\n')
