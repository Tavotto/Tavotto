library(ggplot2)
d <- data.frame(x=c(0,1,1.07,2),y=c(0,1,1.08,2),g=c("A","B","A","B"))
p <- ggplot(d,aes(x,y,colour=g)) + geom_point(shape=19,size=4,stroke=.5,alpha=.6,show.legend=FALSE)
print(p)
