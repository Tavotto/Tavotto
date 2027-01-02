suppressPackageStartupMessages(library(ggplot2))
for (f in list(GeomPoint$draw_panel,GeomPath$draw_panel,GeomPath$handle_na,GeomStep$draw_panel,draw_key_point,draw_key_path,ggplot2:::stairstep,ggplot2:::fix_linewidth,ggplot2:::translate_shape_string)) print(f)
d <- data.frame(x=rep(1:3,2),y=c(2,1,3,5,4,2),g=rep(c('C','B'),each=3))
p <- ggplot(d,aes(x,y,colour=g))+geom_point(aes(shape=g))+geom_line(aes(linetype=g))
for (i in seq_along(p$layers)) p$layers[[i]] <- local({
  item <- p$layers[[i]]
  key <- item$geom$draw_key
  k <- i
  ggplot2::ggproto(NULL, item, geom=ggplot2::ggproto(NULL, item$geom,
    draw_key=function(data,params,size) {
      cat("KEY",k,"\n")
      print(data)
      key(data,params,size)
    }))
})
svglite::svglite("drawkey.svg",width=5,height=4)
print(p)
invisible(dev.off())
