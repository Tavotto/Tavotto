suppressPackageStartupMessages(library(ggplot2))
main <- function(i, p) {
 svglite::svglite(paste0(i,'.svg'),width=5,height=4)
 on.exit(dev.off())
 print(p)
 b <- ggplot_build(p)
 cat(i,'\n')
 for (dim in c("x","y")) {
  s <- b$layout$panel_params[[1]][[dim]]
  print(s$scale$get_transformation()$name)
  print(list(range=s$continuous_range,breaks=s$get_breaks(),labels=s$get_labels(),minor=s$get_breaks_minor()))
 }
 for (l in b$data) print(l)
 print(lapply(b$plot$guides$params,function(p) list(a=p$aesthetic,key=p$key,decor=lapply(p$decor, function(u) u$data))))
}
d <- data.frame(x=1:6,y=c(8,1,NA,2,4,10),z=rep(c("i","j"),each=3))
main("plain",ggplot(d,aes(x,y))+geom_line()+geom_point())
main("merged",ggplot(d,aes(x,y,colour=z))+geom_line(aes(linetype=z),linewidth=1.4,alpha=.4)+geom_point(aes(shape=z),size=4,alpha=.5))
main("logrev",ggplot(d,aes(x,y))+geom_line()+scale_x_log10()+scale_y_reverse())
main("date",ggplot(d,aes(as.Date('2025-03-15')+x*100,y))+geom_line()+scale_y_log10())
main("steps",ggplot(d,aes(x,y))+geom_step(direction="mid",linetype=3))
main("shapes",ggplot(data.frame(x=0:25,y=1),aes(x,y,shape=x)) + geom_point(size=4,fill="blue",colour="red",stroke=1,alpha=.5) + scale_shape_identity())
main("alltypes",ggplot(expand.grid(x=1:3,y=1:6),aes(x,y,linetype=y,group=y))+geom_path(linewidth=1) + scale_linetype_identity())
