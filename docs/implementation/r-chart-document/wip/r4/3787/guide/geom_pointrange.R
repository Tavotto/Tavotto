library(ggplot2)

d <- data.frame(x=rep(c("Day 1","Day 2","Day 3"),each=2),y=c(2,3,-1,4,5,6),
                g=rep(c("C","S"),3))
p <- ggplot(d,aes(x,y,fill=g)) + geom_col(position="dodge") +
     geom_pointrange(aes(colour=g,ymin=y-.4,ymax=y+.3),position=position_dodge(width=.9))

print(p)
