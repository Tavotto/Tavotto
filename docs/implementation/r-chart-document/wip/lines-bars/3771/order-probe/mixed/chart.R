library(ggplot2)
d <- data.frame(x=c(0,0,1,1,1,2,2),y=c(0,0,1,NA,1,2,2),g=c("B","A","B","A","A","B","A"),ink=c("#314159","#CF4828","#314159","#CF4828","#115566","#314159","#CF4828"))
p <- ggplot(d, aes(x,y,group=g,colour=I(ink))) + geom_point(size=4,alpha=.7)
print(p)
