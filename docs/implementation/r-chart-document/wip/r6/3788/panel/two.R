library(ggplot2)
d <- data.frame(x=1:6,y=c(1,4,NA,9,-3,7))
p <- ggplot(d,aes(x,y)) + geom_point() + annotate("rect", xmin=c(2,2),xmax=c(6,6),ymin=c(-Inf,-Inf),ymax=c(-Inf,Inf))
print(p)
