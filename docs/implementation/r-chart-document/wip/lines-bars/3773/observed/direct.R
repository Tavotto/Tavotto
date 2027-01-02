library(ggplot2)
d <- data.frame(x=rep(c("A","C","B"),2),y=c(1,3,7,4,2,5),g=rep(c("first","second"),each=3))
p <- ggplot(d[1:3,], aes(y,x)) + geom_col(orientation="y") + geom_pointrange(aes(xmin=y-.2,xmax=y+.6),orientation="y",shape=21,fill="white",colour="blue")
print(p)
