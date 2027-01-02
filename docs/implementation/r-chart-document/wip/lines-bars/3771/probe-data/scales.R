suppressPackageStartupMessages(library(ggplot2))
source("src/tavotto/resources/chart_r/r_axes.R")
d <- data.frame(site=factor(c("North","East","South","East"),levels=c("North","South","East","West")),y=c(2,1,3,5))
base <- ggplot(d,aes(site,y)) + geom_point()
for(p in list(base, base+scale_x_discrete(drop=FALSE,breaks=c("East","North")),base+coord_cartesian(xlim=c(1,2)),base+scale_x_discrete(limits=rev),base+scale_x_discrete(labels=c("A","B","C")), base+scale_x_discrete(breaks=NULL))) {
 b <- ggplot_build(p); s <- b$layout$panel_scales_x[[1]]; panel <- b$layout$panel_params[[1]]$x
 dput(list(breaks=s$get_breaks(), map=as.numeric(s$map(s$get_breaks())), panel.breaks=panel$get_breaks(), panel.labels=panel$get_labels(), labels=s$get_labels(s$get_breaks()), limits=s$get_limits(), positions=b$data[[1]]$x))
}
