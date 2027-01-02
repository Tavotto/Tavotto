out<-commandArgs(TRUE)[1]
cat(R.version.string,"\n")
for(p in c("ggplot2","svglite","jsonlite","dplyr","tidyr","readr","ragg","Cairo")){
  stopifnot(requireNamespace(p,quietly=TRUE))
  cat(p,as.character(packageVersion(p)),"\n")
}
library(ggplot2)
sink(file.path(out,"methods.txt"))
print(GeomBoxplot$draw_group)
print(GeomViolin$draw_group)
print(GeomViolin$draw_panel)
print(PositionJitter$setup_params)
print(PositionJitter$compute_layer)
print(PositionJitterdodge$compute_panel)
sink()
d <- data.frame(trial=rep(c('A','B'),c(7,8)), v=c(1,2,4,4,5,6,22,1,1,2,4,5,6,8,NA))
base <- ggplot(d,aes(trial,v))
plots <- list(
  boxes=base+geom_boxplot(),
  custom=base+geom_boxplot(fill="tan",alpha=.42,colour="blue",staplewidth=.5),
  notch=base+geom_boxplot(notch=TRUE),
  stage=base+geom_boxplot()+geom_point(size=2,colour="tan"),
  fiddle=base+geom_violin(fill="#499EA5",alpha=.4,linewidth=.75),
  fiddle2=base+geom_violin(quantile.linetype="dashed"),
  mixed=base+geom_violin(fill="#C1CEA7")+geom_boxplot(width=.2),
  byX=ggplot(d,aes(v,trial))+geom_violin(),
  random=base+geom_jitter(),
  no_seed=base+geom_point(position=position_jitter(seed=NULL)),
  seeded=base+geom_point(position=position_jitter(width=.2,seed=93)))
for (nm in names(plots)){
  cat(nm,"\n")
  p<-plots[[nm]]
  svglite::svglite(file.path(out,paste0(nm,".svg")),width=5,height=4)
  built<-ggplot_build(p)
  grid::grid.newpage()
  grid::grid.draw(ggplot_gtable(built))
  invisible(dev.off())
  sink(file.path(out,paste0(nm,".txt")))
  for (i in seq_along(built$data)){
    x <- built$plot$layers[[i]]
    print(class(x$geom));print(class(x$position))
    str(x$computed_geom_params,max.level=2)
    str(x$computed_position,max.level=2)
    print(head(built$data[[i]],3L))
  }
  sink()
}
