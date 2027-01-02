suppressPackageStartupMessages(library(ggplot2))
set.seed(2215L)
sink("methods.txt")
for (object in list(GeomBoxplot$draw_group,GeomViolin$draw_group,GeomRect$draw_panel,
                    PositionJitterdodge$setup_params,PositionJitterdodge$compute_layer,PositionJitterdodge$compute_panel,
                    PositionDodge$setup_params, PositionDodge$compute_panel,
                    draw_key_boxplot,draw_key_polygon,draw_key_smooth)) print(object)
sink()
d <- data.frame(level=rep(c("cold","warm","cool"),c(15,14,6)),
  arm=c(rep(c("A","B"),7),"B",rep(c("B","A"),7),rep("A",6)),
  v=c(-3,-3,1:5,1,1,1,2,2,2,2,NA,-3,-3,-2,-2,-2,-1,0,1,1:5,9,0,1,2,3,4,5))
d$row <- seq_len(nrow(d))
base <- ggplot(d,aes(level,v))
wide <- ggplot(d,aes(v,level))
pair <- ggplot(d,aes(level,v,fill=arm))
g <- ggplot(d,aes(row,v))
minmax <- annotate("rect",xmin=5,xmax=15,ymin=-Inf,ymax=Inf,colour="#4C980E",fill="#7389AC",alpha=.35)
side <- annotate("rect",xmin=-Inf,xmax=20,ymin=-Inf,ymax=2,colour="#598658",fill="#488398",alpha=.55)
vb <- geom_violin(fill="#8DB699",alpha=.48,colour="#70484B",linewidth=.9,quantiles=c(.25,.5,.75),quantile.linetype="dashed")
box <- geom_boxplot(width=.71,alpha=.5,staplewidth=.6,linetype="dashed",colour="#1D3256")
pts <- geom_point(aes(colour=arm),position=position_jitterdodge(seed=125,jitter.width=.45),size=2.3)
plots <- list(
  qi=base+vb,
  qf=base+vb+coord_flip(),
  qr=base+vb+scale_y_reverse(),
  ql=base+geom_violin(quantile.linetype="dotted",quantile.linewidth=1.5,
        quantile.colour="#AA421B",quantiles=.5,fill="#7BB4C4",alpha=.4),
  qg=pair+geom_violin(quantile.linetype="solid",quantile.linewidth=.25,linewidth=1.1),
  qt=ggplot(data.frame(k="one", v=c(-2,-2,-2,-2,1,2,3,4)),aes(k,v))+vb,
  ri=g+minmax+geom_point(),
  rr=g+side+geom_point()+scale_y_reverse(),
  rf=g+side+geom_point()+scale_x_reverse()+coord_flip(),
  rl=g+minmax+geom_point()+scale_x_log10(),
  rd=base+annotate("rect",xmin=-Inf,xmax=Inf,ymin=-1,ymax=2.5,fill="#F78F72")+geom_point(),
  bg=pair+box,
  vs=wide+vb+geom_boxplot(width=.23),
  pd=base+geom_point(aes(colour=arm),position=position_dodge(width=.7)),
  bd=pair+box+pts,
  bp=pair+box+pts+coord_flip(),
  bf=ggplot(d,aes(v,level,fill=arm))+box+pts,
  jq=pair+geom_violin(quantile.linetype="dashed",quantiles=.5)+pts
)
for (nm in names(plots)) tryCatch({
  p <- plots[[nm]] + theme_bw()
  cat(nm,"\n")
  svglite::svglite(paste0(nm,".svg"),width=5,height=4)
  built <- ggplot_build(p)
  grid::grid.newpage()
  grid::grid.draw(ggplot_gtable(built))
  invisible(dev.off())
  sink(paste0(nm,".txt"))
  print(lapply(built$plot$guides$params, function(g) g$key))
  for (i in seq_along(built$data)){
    x <- built$plot$layers[[i]]
    print(class(x$geom));print(class(x$position))
    str(x$computed_geom_params,max.level=2)
    str(x$computed_position,max.level=2)
    str(x$position$setup_params(built$data[[i]]),max.level=2)
    t <- built$data[[i]]
    if(nrow(t)<40)print(t) else print(t[!is.na(t$quantile),])
  }
  sink()
}, error=function(e){
  while(sink.number()>0) sink()
  if(dev.cur()!=1L)invisible(dev.off())
  cat(nm,"ERROR",conditionMessage(e),"\n")
})
