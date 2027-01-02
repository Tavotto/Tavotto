library(ggplot2)
d <- data.frame(t=c(1,1,2,2,3,3), y=c(2,2,0,0,1,1), id=c("B","A","A","B","B","A"))
p <- ggplot(d, aes(t, y, colour=id)) + geom_point(size=6,alpha=.4) + geom_line(linewidth=.9) + geom_point(shape=4,alpha=.6,size=4,stroke=.85)
print(p)
