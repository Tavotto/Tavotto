suppressPackageStartupMessages(library(ggplot2))
source("src/tavotto/resources/chart_r/r_chart_helpers.R")
source("src/tavotto/resources/chart_r/r_layer_helpers.R")
source("src/tavotto/resources/chart_r/r_layer_bars.R")
d <- data.frame(category=rep(c("B","A","C"),2), amount=c(2,5,7,4,6,8), team=rep(c('p','q'),each=3))
p <- ggplot(d,aes(amount,category,fill=team))+geom_col(orientation="y",position="dodge")+coord_flip()
b <- ggplot_build(p)
print(list(raw_orientation=b$plot$layers[[1L]]$computed_geom_params$flipped_aes,
  data_orientation=b$data[[1]]$flipped_aes, x=b$layout$panel_scales_x[[1]]$get_limits(), y=b$layout$panel_scales_y[[1]]$get_limits()))
print(b$data[[1]][c("x","xmin","xmax","y","ymin","ymax","fill")])
for (mode in c("legacy","layer","row")){
  f <- function(p) switch(mode,
    legacy=tavotto_bar(p,category="B",group="p",fill="#635321"),
    layer=tavotto_layer_bar(p,layer=1L,category="B",group="p",fill="#635321"),
    row=tavotto_layer_bar(p,layer=1L,category="B",group="p",row=1L,fill="#635321"))
  painted <- tryCatch(ggplot_build(f(p))$data[[1]]$fill,error=function(e) e$message)
  print(list(mode=mode,result=painted))
}
