suppressPackageStartupMessages(library(ggplot2))
source("src/tavotto/resources/chart_r/r_layer_offsets.R")
d <- data.frame(i=rep(c("B","A","C"),each=6),v=c(-1,2,NA,3,2,-1,4,3,2,5,7,5,-1,3,3,3,3,19),h=rep(c("U","V"),9))
run <- function(seed,wi,he,flip=FALSE) {
  pos <- position_jitterdodge(jitter.width=wi,jitter.height=he,dodge.width=.64,seed=seed)
  p <- ggplot(d, if (flip) aes(v,i,colour=h) else aes(i,v,colour=h)) +
    geom_point(position=pos,na.rm=TRUE) + theme_bw()
  build <- function(x) {
    set.seed(8762L)
    f <- ggplot_build(x)
    list(data=f$data[[1L]],xr=f$layout$panel_params[[1]]$x.range,yr=f$layout$panel_params[[1]]$y.range,after=.Random.seed,future=rnorm(13))
  }
  a <- build(p)
  x<-as.numeric(a$data$x);y<-as.numeric(a$data$y)
  p1 <- tavotto_positions(p, 1L, x, y)
  b <- build(p1)
  p2 <- tavotto_positions(p1, 1L, x, y)
  c <- build(p2)
  p3 <- tavotto_positions(p2, 1L, x, y)
  e <- build(p3)
  eq <- function(l,r) identical(as.numeric(l), as.numeric(r))
  back <- function(u,v)list(seed=identical(u$after,v$after),future=identical(u$future,v$future),x=eq(u$data$x,v$data$x),y=eq(u$data$y,v$data$y),xmin=eq(u$data$xmin,v$data$xmin),xmax=eq(u$data$xmax,v$data$xmax),ymin=eq(u$data$ymin,v$data$ymin),ymax=eq(u$data$ymax,v$data$ymax),xr=eq(u$xr,v$xr),yr=eq(u$yr,v$yr))
  k<-if(is.null(seed)) "NULL" else if(is.na(seed))"auto" else "fixed"
  for (j in 1:3) {
    v <- list(b,c,e)[[j]]
    differences<-unlist(back(a,v))
    cat(k, wi, he, flip, j, a$after[2], v$after[2], paste(names(differences)[!differences],collapse=","),"\n")
  }
}
for(s in list(NULL,NA_integer_,415L))for(w in c(.3,0))for(h in c(0,.13))for(f in c(FALSE,TRUE))run(s,w,h,f)
