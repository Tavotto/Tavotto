library(ggplot2)
z <- data.frame(x=c(1,3,4,7,8,10),v=c(1.5,3.1,NA,6.2,2,4.6))
p <- ggplot(z,aes(x,v)) + geom_point(colour="#E17044",size=3,na.rm=TRUE) + geom_vline(xintercept=4,linewidth=1.1,colour="#4E3C9A") + scale_x_reverse() + labs(title="Measurements") + theme_bw()
print(p)
