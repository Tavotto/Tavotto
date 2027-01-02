suppressPackageStartupMessages(library(ggplot2))
library(jsonlite)
for(f in c("theme","layers","layer_helpers","layer_ranges","ranges")) {
 if(f == 'layers')next
 source(file.path('src/tavotto/resources/chart_r',paste0('r_',f,'.R')))
}
need <- function(ok,code,...) if(!isTRUE(ok))stop(code)
d <- data.frame(a=letters[1:3],v=c(5,2,-2))
p <- ggplot(d,aes(a,v))+geom_col()
for(k in c('error','range','cross')) {
  plt <- p + switch(k,error=geom_errorbar(aes(ymin=v-.3,ymax=v+.2),width=.2),range=geom_linerange(aes(ymin=v-.3,ymax=v+.2)),cross=geom_crossbar(aes(ymin=v-.3,ymax=v+.2),width=.25))
  show <- function(plot) {
     b <- ggplot_build(plot)
     params <- b$plot$layers[[2]]
     d <- b$data[[2]]
     item <- read_ranges(d,d,identity,params)
     cat(k,toJSON(list(data=item$data,style=item$guide$style),auto_unbox=TRUE,null='null'),"\n")
     invisible(item)
  }
  show(plt)
  part <- if(k=='cross') "middle_gp" else "data"
  plt <- tavotto_range(plt,2L,part,"colour","#234567")
  plt <- tavotto_range(plt,2L,part,"linewidth",1.33)
  if(k=='cross') {
    plt <- tavotto_range(plt,2L,"box_gp","colour","#AA4433")
    plt <- tavotto_range(plt,2L,"data","fill","#FFDDEE")
  }
  style <- show(plt)$guide$style
  stopifnot(style$line$color=='#234567',style$line$linewidth==stroke(1.33))
  if(k=='cross')stopifnot(style$box$color=='#AA4433',style$box$fill=='#FFDDEE')
  svglite::svglite(file.path(Sys.getenv("R3DIR"),paste0("range-helper-",k,".svg")),5,4)
  print(plt);dev.off()
}
