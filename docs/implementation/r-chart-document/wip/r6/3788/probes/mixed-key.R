suppressPackageStartupMessages(library(ggplot2))
env <- new.env()
pdf(NULL)
source(commandArgs(trailingOnly=TRUE)[1L],local=env)
for (f in c("helpers","bars","bands")) source(paste0("src/tavotto/resources/chart_r/r_layer_",f,".R"))
base <- env$fig
pal <- base + scale_fill_manual(values=c('#123456','#345678','#890123')) + scale_colour_manual(values=c('#567890','#345678','#567812'))
rev <- pal+guides(fill=guide_legend(reverse=TRUE),colour=guide_legend(reverse=TRUE))
for (fig in list(base,pal,rev,tavotto_layer_bar(rev,1L,NULL,'A',fill='#334455'),tavotto_band(rev,2L,c(1),3,TRUE,'linewidth',2.2),tavotto_band(rev,2L,c(1),3,FALSE,'facecolor','#013022'))) {
  b <- ggplot_build(fig); p <- b$plot
  print(sapply(p$layers,function(l) class(l$geom)[1L]))
  print(lapply(p$layers,function(l)l$aes_params));print(lapply(p$layers,function(l)names(l$computed_mapping)))
  print(lapply(p$guides$params,function(g)g$key)); print(lapply(p$guides$params,function(g)lapply(g$decor,function(deco)deco$data)))
  print(lapply(b$data,function(d)unique(d[c("group","fill","colour","alpha")])))
  gt <- ggplot_gtable(b)
  k <- gt$grobs[[which(gt$layout$name=="guide-box-top")]]$grobs[[1]]$grobs[1:3]
  print(lapply(k,function(o)sapply(o$children,function(x)paste(x$gp$fill,x$gp$col,sep="/"))))
}
for (a in c(.3215,.32,.001,.003,1/255,.997,.999,0,1))cat("R",format(a,digits=16L),scales::alpha("#875379",a)," ",scales::alpha(rep("#875379",2L),rep(a,2L)),"\n")
invisible(dev.off())
