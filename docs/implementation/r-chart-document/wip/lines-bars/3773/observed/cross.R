library(ggplot2)
d <- data.frame(x=rep(c("A","C","B"),2),y=c(1,3,7,4,2,5),g=rep(c("first","second"),each=3))
p <- ggplot(d, aes(x,y,fill=g)) + geom_col(position="dodge") + geom_crossbar(aes(ymin=y-.6,ymax=y+.7),position=position_dodge(.9),width=.25)
print(p)
