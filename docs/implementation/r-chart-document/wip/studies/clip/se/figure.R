library(ggplot2)
z <- data.frame(x=c(21,3,5,21,7),v=c(-12,3,5,-12,7))
p <- ggplot(z,aes(x,v)) + geom_point(size=2.8,colour="#196792") + coord_cartesian(xlim=c(0,10),ylim=c(0,10),expand=FALSE) + theme_bw() + labs(title="Narrow range")
print(p)
