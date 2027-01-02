library(ggplot2)
z <- data.frame(i=c(-5,-2,0,1,3,4,5,6,8),v=c(-1,2,2,6,1,4,9,4,8))
p <- ggplot(z,aes(i,v)) + geom_smooth(method="lm",formula=y~x, n=32,level=.83,linewidth=.7,alpha=.42,colour="#2b6385",fill="#629874") + coord_cartesian(xlim=c(1,4)) + labs(title="Measurements") + theme_bw()
print(p)
