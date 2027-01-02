library(ggplot2)
d <- data.frame(x=rep(1:6,2), y=c(1,4,5,3,8,11,6,5,7,6,2,5), ink=rep(c("#472275","#267558"),6), g=rep(c("North","South"),each=6))
p <- ggplot(d,aes(x,y))+geom_point(colour="#4A5758",size=2.7,alpha=.4)
print(p)
