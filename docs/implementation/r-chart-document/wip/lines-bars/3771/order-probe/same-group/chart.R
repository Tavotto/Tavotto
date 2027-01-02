library(ggplot2)
d <- data.frame(x=c(1,1,2,2),y=c(2,2,6,6),g=c("A","B","B","A"))
p <- ggplot(d, aes(x,y,group=g)) + geom_point(size=3,alpha=.7)
print(p)
