library(ggplot2)

d <- data.frame(x=rep(1:2,4),y=c(3,4,-2,5,4,3,1,5),
                g=rep(c("A","B"),each=4),h=rep(rep(c("I","II"),each=2),2))
p <- ggplot(d,aes(x,y,colour=g,shape=h)) + geom_point(size=3) + guides(colour=guide_legend(position="left"),shape=guide_legend(position="top"))

print(p)
