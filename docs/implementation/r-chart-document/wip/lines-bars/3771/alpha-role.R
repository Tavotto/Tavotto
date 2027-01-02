library(ggplot2)
source('src/tavotto/resources/chart_r/r_layer_helpers.R')
source('src/tavotto/resources/chart_r/r_layer_lines.R')
source('src/tavotto/resources/chart_r/r_lines.R')
source('src/tavotto/resources/chart_r/r_axes.R')
need <- function(x,...) stopifnot(x)
d <- data.frame(x=1:4,y=c(3,6,4,7),site=LETTERS[1:4],
  edge=c('#26445F','#26445F','transparent','#26445F'),
  face=c('#BA476A','transparent','#BA476A',NA))
p <- ggplot(d,aes(x,y,group=site))+geom_point(aes(colour=I(edge), fill=I(face)), shape=21, size=4)
change <- function(plot,n,v) tavotto_trace(plot,1L,n,NULL,"alpha",v,FALSE)
q <- change(change(change(change(p,1L,0),2L,.5),3L,.5),4L,.5)
for(plot in list(p,q)) {
  b <- ggplot_build(plot)$data[[1]]
  rownames(b) <- b$group
  print(b[,c('shape','colour','fill','alpha')])
  print(point_styles(b))
}
