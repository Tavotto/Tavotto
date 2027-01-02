library(ggplot2)
z <- data.frame(x=c(1,2,4,5,-2),y=c(3,5,2.5,-2,1),u=c(5,4,1,NA,1),v=c(3,2.5,3,4,3))
p <- ggplot(z,aes(x,y)) + geom_segment(aes(xend=u,yend=v),linewidth=.9,alpha=.75,na.rm=TRUE,colour="#754211",lineend="round") + labs(title="Measurements") + theme_bw()
print(p)
