suppressPackageStartupMessages(library(ggplot2))
source("src/tavotto/resources/chart_r/r_layer_offsets.R")
d <- data.frame(x=1:5, y=c(1,2,3,NA_real_,5))
next_item <- function(p) {
  set.seed(1011)
  shown <- ggplot_build(p)$data[[1]]
  list(shown=shown, sample=sample(1:100,8), value=rnorm(5), seed=.Random.seed)
}
for (seed in list(NA, NULL, 443L)) for (w in list(NULL, 0, .2)) for (h in list(NULL, 0, .6)) {
  p <- ggplot(d,aes(x,y))+geom_point(position=position_jitter(width=w,height=h,seed=seed))
  a <- next_item(p)
  b <- next_item(tavotto_positions(p,1L,a$shown$x,a$shown$y))
  stopifnot(identical(a[-1L],b[-1L]),identical(a$shown$x,b$shown$x),identical(a$shown$y,b$shown$y))
  cat("passed",as.character(seed),w,h,"\n")
}
