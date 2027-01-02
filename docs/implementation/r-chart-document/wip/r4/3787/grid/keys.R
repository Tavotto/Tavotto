suppressPackageStartupMessages({library(ggplot2);library(grid);library(svglite);library(jsonlite)})
base <- file.path(Sys.getenv("E"),"grid")
setwd(base)
d<-data.frame(x=rep(c(1,2),4),y=c(3,4,-2,5,4,3,1,5),g=rep(c("a","b"),each=4),h=rep(rep(c("q","z"),each=2),2))
q<-ggplot(d,aes(x,y,colour=g,shape=h)) + geom_point(size=3)
e<-transform(d,g=ifelse(g=="b" & h=="z", NA, g))
r<-ggplot(e,aes(x,y,colour=g))+geom_point()
s<-ggplot(d[1:6,],aes(x,y,fill=g))+geom_col(position="dodge")
with_error<-function(geom) {
 s<-ggplot(d[d$h=="z",],aes(x,y,fill=g))+geom_col(position="dodge")
 s+geom(aes(colour=g,ymin=y-1,ymax=y+1),position=position_dodge(width=.9))
}
plots<-list(many=q,partial=q+scale_colour_discrete(breaks="a"),none=q+theme(legend.position="none"),
 na=r+scale_colour_discrete(na.value="gold"),err=with_error(geom_errorbar),linerange=with_error(geom_linerange),
 pointrange=with_error(geom_pointrange),cross=with_error(geom_crossbar),override=r+guides(colour=guide_legend(override.aes=list(shape=17, size=6))))
for (n in names(plots)){
 plot<-plots[[n]]
 b<-ggplot_build(plot)
 cat("\n====",n,"\n");print(b$data[[1]][,intersect(c("group","colour","fill","shape"),names(b$data[[1]]))])
 for (a in b$plot$guides$params){
   print(a$aesthetic);print(a$key)
   for (k in names(a$decor)) {
    cat("decor",k,"\n");print(a$decor[[k]]$data)
   }
 }
 device<-svgstring(width=5,height=4)
 gt<-ggplotGrob(plot)
 i<-which(gt$layout$name=="guide-box-right")
 box<-gt$grobs[[i]]
 for (j in which(box$layout$name=="guides")) {
   g<-box$grobs[[j]]$grobs[[1]]
   print(names(g$children))
   for (k in g$children) print(k$gp)
 }
 grid.newpage();grid.draw(gt);invisible(dev.off())
 writeLines(tail(device(),1),paste0("keys_",n,".svg"))
}
