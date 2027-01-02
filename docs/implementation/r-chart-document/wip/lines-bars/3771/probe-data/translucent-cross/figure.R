library(ggplot2)
d <- data.frame(x=1:2,y=1:2,mark=c(3,4))
p <- ggplot(d, aes(x,y,group=1)) + geom_point(aes(shape=I(mark)), colour="#0044EE", alpha=.5, stroke=3, size=12)
print(p)
