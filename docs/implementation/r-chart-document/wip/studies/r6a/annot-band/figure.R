library(ggplot2)
z <- data.frame(x=c(1,3,4,7,8,10),v=c(1.5,3.1,NA,6.2,2,4.6))
p <- ggplot(z,aes(x,v)) + geom_point(colour="#E17044",size=3,na.rm=TRUE) + annotate("rect",xmin=2,xmax=5,ymin=-Inf,ymax=Inf,fill="#7855AD",alpha=.21) + labs(title="Measurements") + theme_bw()
print(p)
