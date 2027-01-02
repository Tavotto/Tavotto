suppressPackageStartupMessages(library(ggplot2))
library(grid)
library(svglite)
dir <- commandArgs(TRUE)[1]
dir.create(dir, recursive=TRUE,showWarnings=FALSE)
d <- data.frame(x=c(1,2,2,4),y=c(1,2,3,3))
p <- ggplot(d, aes(x, y)) + geom_point() + theme_void() + theme(plot.margin=margin())
layer <- function(head,...) p + annotate("segment", x=1, y=3, xend=4, yend=1, colour="#1298C5", arrow=head, ...)
ex <- list(
  open=layer(arrow()),
  first=layer(arrow(ends="first",type="closed",angle=35,length=unit(4,"mm")),linewidth=1.5,alpha=.6),
  both=layer(arrow(ends="both",type="closed"),arrow.fill="#AF4634",lineend="square",linejoin="mitre"),
  hollow=layer(arrow(type="closed"),arrow.fill=NA,linetype=2),
  dashed=layer(arrow(ends="both",length=unit(11,"pt")),linewidth=1.3,linetype="dashed",lineend="round"),
  zero=p + annotate("segment",x=1,y=1,xend=1,yend=1,arrow=arrow(),colour="#1298C5"),
  multi=p+annotate("segment",x=c(1,2),y=c(1,3),xend=c(2,4),yend=c(2,1),arrow=arrow(ends="both"),colour="#1298C5"),
  angle=layer(arrow(angle=80,ends="last",type="closed",length=unit(5,"mm")))+scale_y_reverse()+coord_flip(),
  tiny=layer(arrow(length=unit(.1, "npc"))))
for (name in names(ex)) tryCatch({
  svglite(file.path(dir, paste0(name,".svg")), width=5,height=4)
  b=ggplot_build(ex[[name]])
  par=b$plot$layers[[2]]$computed_geom_params
  print(b$plot)
  cat(name, "arrow",str(par$arrow),"fill",par$arrow.fill,"lineend",par$lineend,"join",par$linejoin,"\n")
  invisible(dev.off())
},error=function(e){
  if (dev.cur()!=1L)invisible(dev.off())
  cat(name,"ERROR",conditionMessage(e),"\n")
})
