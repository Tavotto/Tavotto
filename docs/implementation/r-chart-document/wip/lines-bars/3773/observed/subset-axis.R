library(ggplot2)
d <- data.frame(x=rep(c("C","A","B"),2),y=c(6,-2,1,-3,-2,4),g=rep(c("p","q"),each=3))
p <- ggplot(d, aes(x,y,fill=g)) + geom_col(position="dodge") +
 scale_x_discrete(limits=c("A","B","C","D"),drop=FALSE,breaks=c("C","A"),labels=c("gamma","alpha")) + coord_flip()
print(p)
