library(ggplot2)
source('src/tavotto/resources/chart_r/r_layer_helpers.R')
source('src/tavotto/resources/chart_r/r_layer_lines.R')
test <- function(code, opa) {
  d <- data.frame(x=1:5,y=c(3,6,4,7,1),site=LETTERS[1:5])
  p <- ggplot(d,aes(x,y,group=site))+geom_point(shape=code,stroke=0,colour="#268ABD",fill=NA,alpha=opa,size=4)
  change <- function(plot,n,prop,v) tavotto_trace(plot,1L,n,NULL,prop,v,FALSE)
  p <- change(p,1L,"fill","#BA476A")
  p <- change(p,2L,"alpha",.6)
  p <- change(change(p,3L,"fill","#BA476A"),3L,"alpha",.6)
  p <- change(change(p,4L,"alpha",.6),4L,"fill","#BA476A")
  data <- ggplot_build(p)$data[[1]]
  rgba <- col2rgb(scales::alpha(data$fill, data$alpha), alpha=TRUE)
  stopifnot(all(rgba[,1] == c(186,71,106,0)), all(rgba[,2] == c(255,255,255,153)))
  stopifnot(all(rgba[,3] == c(186,71,106,153)), all(rgba[,4] == rgba[,3]))
  stopifnot(is.na(data$fill[5]), identical(data$alpha[5],opa))
  cat("shape",code,"alpha",opa,"colour only",rgba[,1],"alpha only",rgba[,2],"combined",rgba[,3],"\n")
}
for (code in c(21L:25L)) for (opa in c(.5,NA_real_)) test(code,opa)
