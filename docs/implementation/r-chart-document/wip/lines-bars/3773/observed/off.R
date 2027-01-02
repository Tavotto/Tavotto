library(ggplot2)
d <- data.frame(x=rep(c("A","C","B"),2),y=c(1,3,7,4,2,5),g=rep(c("first","second"),each=3))
p <- ggplot(d[1:3,], aes(x,y)) + geom_col() + geom_pointrange(aes(ymin=y-.8,ymax=y+.7),shape=NA_integer_,na.rm=TRUE)
print(p)
