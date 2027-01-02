suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(cat=rep(letters[1:2],2),y=c(1,4,-2,3),g=rep(letters[1:2],each=2))
p <- ggplot(d,aes(cat,y,fill=g))+geom_col(position="dodge")
for(layer in list(geom_linerange(aes(ymin=y-.3,ymax=y+.5),position=position_dodge(.9)),
                   geom_errorbar(aes(ymin=y-.3,ymax=y+.5),width=.2,position=position_dodge(.9)),
                   geom_crossbar(aes(ymin=y-.3,ymax=y+.5),width=.2,position=position_dodge(.9)),
                   geom_crossbar(aes(ymin=y-.3,ymax=y+.5),width=.2,position=position_dodge(.9),fill='white',middle.colour='yellow',middle.linewidth=3,box.colour='blue',box.linewidth=1.2),
                   geom_linerange(aes(ymin=y-.3,ymax=y+.5),position=position_dodge(.9),colour='steelblue'),
                   geom_errorbar(aes(ymin=y-.3,ymax=y+.5,colour=g),width=.2,position=position_dodge(.9)))) {
  plot <- p+layer
  b <- ggplot_build(plot)
  s <- b$plot$layers[[2]]
  cat('GEOMETRY',class(layer$geom)[1],'\n')
  print(s$geom$required_aes)
  print(s$geom$non_missing_aes)
  print(s$computed_mapping)
  str(layer$geom_params,max.level=2)
  str(s$computed_geom_params,max.level=2)
  print(b$data[[2]])
  print(lapply(b$plot$guides$params,function(p)p$aesthetic))
}
print(GeomCrossbar$setup_params)
print(GeomLinerange$draw_panel)
