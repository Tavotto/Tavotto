library(ggplot2)
d <- data.frame(x=1:6,y=c(1,4,NA,9,-3,7))
p <- ggplot(d,aes(x,y)) + geom_point() + annotate("rect", xmin=5,xmax=1,ymin=Inf,ymax=-Inf)
print(p)
