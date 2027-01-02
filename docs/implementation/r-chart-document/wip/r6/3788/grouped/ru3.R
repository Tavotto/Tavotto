library(ggplot2)
d <- data.frame(x=1:6,y=c(1,4,NA,9,-3,7))
p <- ggplot(d,aes(x,y)) + annotate("rect",xmin=-Inf,xmax=5,ymin=-Inf,ymax=Inf,colour="red",alpha=.4) + geom_point() + coord_flip() + scale_x_reverse()
print(p)
