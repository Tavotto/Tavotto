suppressPackageStartupMessages(library(ggplot2))
source("src/tavotto/resources/chart_r/r_layer_helpers.R")
source("src/tavotto/resources/chart_r/r_layer_labels.R")
cat("ggplot2",as.character(packageVersion("ggplot2")),"\n")
d <- data.frame(visit=c("A","B","C","D"),n=c(3,5,2,4))
N <- 0L
for (flip in c(FALSE,TRUE)) for (zoom in c(FALSE,TRUE)) for (angle in c(0,90)) {
  for (align in list(list(vjust="inward",hjust="inward"),list(vjust=-.3,hjust=.5),list(vjust="outward",hjust="inward"))) {
    p <- ggplot(d,aes(visit,n)) + geom_col() +
      geom_text(aes(label=visit),size=10,size.unit="pt",angle=angle,vjust=align$vjust,hjust=align$hjust) +
      scale_y_continuous(limits=c(0,7)) + ggtitle("Week")
    if (flip) p <- p+coord_flip()
    built <- ggplot_build(p)
    original <- built$data[[2]]
    xy <- built$layout$coord$transform(original,built$layout$panel_params[[1L]])
    h <- ggplot2:::compute_just(original$hjust,xy$x,xy$y,xy$angle)
    v <- ggplot2:::compute_just(original$vjust,xy$y,xy$x,xy$angle)
    point <- c(2.3,7.2)
    if (flip) point <- rev(point)
    q <- p
    if (zoom) q <- tavotto_label(q,2L,1L,"size",19,1,h[1L])
    q <- tavotto_label(q,2L,1L,"position",point,1,h[1L])
    if (!zoom) q <- tavotto_label(q,2L,1L,"size",19,1,h[1L])
    qb <- ggplot_build(q)
    x <- qb$data[[2]]
    stopifnot(identical(qb$data[[1]],built$data[[1]]),identical(qb$layout$panel_params[[1]]$x.range,built$layout$panel_params[[1]]$x.range),
        identical(qb$layout$panel_params[[1]]$y.range,built$layout$panel_params[[1]]$y.range),identical(x$label,original$label),
        all(x$x==c(2.3,2,3,4)),all(x$y==c(7.2,5,2,4)), all(h==x$hjust),
        all(abs(v * original$size-x$vjust*x$size)<1e-8),all(x$size==c(19,10,10,10)))
    N <- N + 1L
  }
}
stopifnot(grDevices::dev.cur()==1L)
cat("tests",N,"successful\n")
