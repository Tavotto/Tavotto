library(ggplot2)
source("src/tavotto/resources/chart_r/r_axes.R")
need <- function(ok,code) if (!isTRUE(ok)) stop(code)
d <- data.frame(x=c(1,3,5,7,12,55), y=c(-4,7,8,3,6,10), a=rep(c("one","two"),3))
base <- ggplot(d, aes(x,y))
kinds <- c("linear","log","reverse","date","category")
handlers <- list(list(x=kinds, y=kinds, flip=TRUE))
for (p in list(base + geom_line() + scale_x_log10()+scale_y_reverse(),
               base + geom_point() + coord_cartesian(reverse="xy"),
               base + geom_point(aes(x=a)) + coord_flip(),
               base + geom_step(aes(as.Date("2025-01-01")+x*10,y),direction="mid"))) {
 check_panel(p,handlers)
 b <- ggplot_build(p); p0 <- b$layout$panel_params[[1]]
 scales <- axis_scales(b,handlers)
 a <- axis_fields(p0,scales,b$layout$coord$labels(b$plot$labels))
 print(jsonlite::toJSON(a,auto_unbox=TRUE,digits=NA))
 for (dim in c("x","y")) {
  v <- a[[dim]]
  stopifnot(length(v$major)==length(v$labels), length(v$limits)==2L, diff(v$limits)>0, all(diff(unlist(v$major))>0))
 }
}
