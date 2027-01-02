library(ggplot2)
z <- data.frame(x=c(-3,-3,0,0,5,5,6,8,8,19,21,NA),v=c(2,2,-3,-3,6,6,4,5,5,4,3,-1),
 g=factor(rep(c("u$","we_2%\""),6),levels=c("we_2%\"","u$")))
p <- ggplot(z,aes(x,v,colour=g)) + geom_point(na.rm=TRUE,size=3.8) + coord_cartesian(xlim=c(0,10),ylim=c(0,10),expand=FALSE) + theme_bw() + labs(title="Narrow range")
print(p)
