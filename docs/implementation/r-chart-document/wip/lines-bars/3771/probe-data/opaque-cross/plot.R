library(ggplot2)
d <- data.frame(x=1:2, y=1:2)
p <- ggplot(d,aes(x,y)) + geom_point(shape=3,colour="#0044EE",alpha=1,size=12,stroke=3)
print(p)
