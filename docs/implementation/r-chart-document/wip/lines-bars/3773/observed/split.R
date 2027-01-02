library(ggplot2)
d <- data.frame(x=rep(c("A","C","B"),2),y=c(1,3,7,4,2,5),g=rep(c("first","second"),each=3))
p <- ggplot(d, aes(x,y)) + geom_col(aes(fill=g),position="dodge") + geom_point(aes(group=g),position=position_dodge(.9))
print(p)
