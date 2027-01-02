library(ggplot2)
d <- data.frame(x=1:6,y=c(1,4,NA,9,-3,7))
p <- ggplot(d,aes(x,y)) + annotate("rect",xmin=2,xmax=Inf,ymin=1,ymax=Inf,colour="red",alpha=.35) + geom_point() + scale_x_log10()
print(p)
