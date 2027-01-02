suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(t=c(1,2,3,4,5,6,8),r=c(-1,0,-3,2,1,2,2))
p <- ggplot(d,aes(t,r)) +
  geom_ribbon(aes(ymin=r-1,ymax=r+.75),fill="#378DAB",alpha=.52) +
  annotate("rect",xmin=-Inf,xmax=4,ymin=-Inf,ymax=1.5,fill="#C47B57",colour="#824230",alpha=.39) +
  geom_point(colour="#314445",size=2.6) + scale_y_reverse() + coord_flip() + theme_bw()
print(p)
