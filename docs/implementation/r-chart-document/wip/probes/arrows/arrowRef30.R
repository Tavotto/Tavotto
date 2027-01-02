suppressPackageStartupMessages(library(ggplot2))
d <- Sys.getenv("folder")
for(a in c("solid","dashed"))for(t in c("inside","tail","head","both")){
  f <- file.path(d, paste0(a, "-", t, ".svg"))
  z <- data.frame(x = if(t %in% c("tail","both")) -40 else 22,
                  xend = if(t %in% c("head","both")) 213 else 155,
                  y=60,yend=60)
  g <- ggplot(z,aes(x,y,xend=xend,yend=yend)) +
    geom_segment(linetype=a,alpha=.7,linewidth=.703,colour="#006699",arrow.fill="#9A2139",
                 arrow=grid::arrow(ends="last",type="closed",angle=atan(26/50)*180/pi,
                                   length=grid::unit(sqrt(26^2+50^2)/72,"inches"))) +
    coord_cartesian(expand=FALSE,xlim=c(0,200),ylim=c(0,120)) +
    theme_void() + theme(plot.margin=grid::unit(c(0,0,0,0),"pt"))
  svglite::svglite(f,width=200/72,height=120/72,bg="white",fix_text_size=FALSE)
  print(g)
  invisible(dev.off())
  txt <- readLines(f,warn=FALSE)
  print(grep("^<(line |polygon |polyline )",txt,value=TRUE))
}
