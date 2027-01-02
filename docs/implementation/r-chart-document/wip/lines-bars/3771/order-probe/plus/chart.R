library(ggplot2)
d <- data.frame(x=c(1,1,2,2,3,3),y=c(0,0,2,2,1,1),g=c("A","B","B","A","B","A"))
p <- ggplot(d, aes(x,y,colour=g)) + geom_point(size=4,stroke=.85,shape=3,alpha=.6)
print(p)
