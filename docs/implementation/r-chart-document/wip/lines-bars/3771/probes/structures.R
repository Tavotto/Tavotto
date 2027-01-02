suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=c(6,2,4,1,3,5), y=c(12,8,NA,4,20,15),gp=rep(c("b","a","b"),2))
base <- ggplot(d,aes(x,y))
cases <- list(
 reverse=base+geom_line()+scale_x_reverse()+scale_y_reverse(),
 reversecoord=base+geom_line()+coord_cartesian(reverse="xy"),
 doubleinvert=base+geom_line()+scale_x_reverse()+coord_cartesian(reverse="x"),
 date=base+geom_step(aes(as.Date("2025-01-01")+x*100,y),direction="mid"),
 flip=base+geom_point(aes(x=gp,colour=gp))+coord_flip(),
 variant=base+geom_path(aes(colour=x,alpha=x),show.legend=FALSE)+geom_point(aes(size=x),show.legend=FALSE),
 duplicates=base+geom_point(aes(colour=gp))+scale_colour_manual(values=c("red","red")),
 theme=base+geom_line()+theme(panel.grid.major=element_blank()),
 bylabel=base+geom_point(aes(x=factor(x),colour=gp))+scale_x_discrete(limits=as.character(6:1)),
 log=base+geom_line()+scale_x_log10()+scale_y_log10(),
 logstep=base+geom_step(direction="mid")+scale_x_log10()+scale_y_log10(),
 hidden=base+geom_line(aes(colour=gp))+theme(legend.position="none"),
 nospace=base+geom_path()+coord_cartesian(expand=FALSE),
 orient=base+geom_step(direction="hv",orientation="y"),
 formula=base+geom_line()+scale_y_log10(labels=scales::label_math(10^.x))
)
for (n in names(cases)) {
 cat("\n-- ",n," --\n")
 p <- cases[[n]]
 svglite::svglite(paste0("struct-",n,".svg"),width=5,height=4)
 b <- ggplot_build(p)
 param <- b$layout$panel_params[[1]]
 print(b$layout$coord$reverse)
 print(param$reverse)
 for (dim in c("x","y")) {
   s <- param[[dim]]
   cat(dim,"scale",s$scale$get_transformation()$name,"range",s$continuous_range,"breaks",s$get_breaks(),"minor",s$get_breaks_minor(),"\n")
   print(s$get_labels())
 }
 for (part in b$data) print(part)
 print(lapply(b$plot$guides$params,function(p) list(a=p$aesthetic,key=p$key,decor=lapply(p$decor,function(w) w$data))))
 print(p)
 invisible(dev.off())
}
