library(ggplot2)
d <- data.frame(x=c(1,2,3,4),y=c(4,3,6,2),g=c("A","A","B","B"))
s <- data.frame(x=c(-6,1,2,3,4,11),y=c(2,5,2,4,3,5))
p <- ggplot(d,aes(x,y)) + geom_col(aes(fill=g),alpha=.5,position="identity") +
    geom_point(data=s,colour="#943842") + coord_cartesian(xlim=c(.1,4.9)) + theme_bw()
print(p)
