library(ggplot2)
z <- data.frame(x=c(.1,1,5,21,42,74,999,2100),v=c(1,3,4,10,6,8,4,7))
p <- ggplot(z,aes(x,v)) + geom_point(size=3.8,shape=1,colour="#723419") + scale_x_log10() + scale_y_reverse() + coord_cartesian(xlim=c(4,100),ylim=c(0,10)) + theme_bw() + labs(title="Reversed")
print(p)
