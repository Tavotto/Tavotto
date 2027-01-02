suppressPackageStartupMessages(library(ggplot2))
d <- Sys.getenv("folder")
for(a in c("solid","dashed"))for(k in c("open","hollow","filled")){
    for(x in c(37,155)){
         z <- data.frame(x=22,y=60,xend=x,yend=60)
         g <- ggplot(z,aes(x,y,xend=xend,yend=yend)) +
           geom_segment(linetype=a,alpha=.7,linewidth=.703,colour="#006699",arrow.fill=if(k=="hollow") NA else "#9A2139",
                 arrow=grid::arrow(ends="last",type=if(k=="open") "open" else "closed",angle=atan(26/50)*180/pi,
                                   length=grid::unit(sqrt(26^2+50^2)/72,"inches"))) +
           coord_cartesian(expand=FALSE,xlim=c(0,200),ylim=c(0,120)) +
           theme_void() + theme(plot.margin=grid::unit(c(0,0,0,0),"pt"))
         f <- file.path(d,paste(a,k,x,"svg",sep="."))
         svglite::svglite(f,width=200/72,height=120/72,bg="white",fix_text_size=FALSE)
         print(g)
         invisible(dev.off())
         if(a=="dashed" && x==37)print(grep("^<(line |polygon |polyline )",readLines(f,warn=FALSE),value=TRUE))
    }
}
