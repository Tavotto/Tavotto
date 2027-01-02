library(ggplot2)
z <- data.frame(x=c(1,3,4,7,8,10),v=c(1.5,3.1,NA,6.2,2,4.6))
p <- ggplot(z,aes(x,v)) + geom_point(colour="#E17044",size=3,na.rm=TRUE) + annotate("segment",x=1,xend=8,y=1.5,yend=2,linewidth=1.4,colour="#824C59") + labs(title="Measurements") + theme_bw()
print(p)
