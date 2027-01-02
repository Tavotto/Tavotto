library(ggplot2)
z <- data.frame(x=c(-7,1,2,2.1,9,9.5,17,19),v=c(3,1,5,5,9,8,5,2))
p <- ggplot(z,aes(x,v)) + geom_point(size=2.8,colour="#196792") + geom_line(colour="#7C4B36",linewidth=.83) + coord_cartesian(xlim=c(0,10),ylim=c(0,10),expand=FALSE) + theme_bw() + labs(title="Narrow range")
print(p)
