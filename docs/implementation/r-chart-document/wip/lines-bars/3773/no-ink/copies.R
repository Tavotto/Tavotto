library(ggplot2)
library(svglite)
source("src/tavotto/resources/chart_r/r_layer_helpers.R")
source("src/tavotto/resources/chart_r/r_layer_lines.R")
source("src/tavotto/resources/chart_r/r_layer_ranges.R")
render <- function(p, i, name) {
  path <- paste0("../no-ink/", name, ".svg")
  svglite(path, width=5,height=4)
  print(p)
  dev.off()
  data <- ggplot_build(p)$data[[i]]
  cat(name,"fill",data$fill[1],"alpha",data$alpha[1],"\n")
  print(head(grep("<circle",readLines(path),value=TRUE),1))
}
d <- data.frame(x=1:2,y=c(3,6))
for (alpha in c(.5, NA_real_)) {
  p <- ggplot(d,aes(x,y)) + geom_point(shape=21,stroke=0,fill=NA,colour="#2B6688",size=4,alpha=alpha)
  id <- unique(ggplot_build(p)$data[[1]]$group)
  q <- tavotto_trace(p,1L,id,NULL,"fill","#BA476A",FALSE)
  render(p,1,paste0("point-",alpha,"-source"))
  render(q,1,paste0("point-",alpha,"-copy"))
  p <- ggplot(d,aes(x,y)) + geom_col(fill="grey85") + geom_pointrange(aes(ymin=y-1,ymax=y+1),shape=21,stroke=0,fill=NA,colour="#2B6688",size=1,alpha=alpha)
  q <- tavotto_range(p,2L,"face","fill","#BA476A")
  render(p,2,paste0("interval-",alpha,"-source"))
  render(q,2,paste0("interval-",alpha,"-copy"))
}
