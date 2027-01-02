library(ggplot2)
p <- ggplot() + annotate("segment",x=c(0,1),xend=c(1,2),y=c(1,1),yend=c(1,3),colour="steelblue",linewidth=.8) + annotate("text",x=1,y=2.5,label="Sample",size=4) + labs(title="Measurements") + theme_bw()
print(p)
