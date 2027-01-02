library(ggplot2)
d <- data.frame(x=c(1,1,2,2),y=c(2,2,6,6),g=c("A","B","B","A"))
p <- ggplot(d, aes(x,y,colour=g)) + geom_point(aes(shape=g), size=4,stroke=.85,alpha=.6) + scale_shape_manual(values=c(A=3, B=19))
print(p)
