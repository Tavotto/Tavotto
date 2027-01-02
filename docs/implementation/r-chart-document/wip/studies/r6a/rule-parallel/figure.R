library(ggplot2)
z <- data.frame(x=c(1,3,4,7,8,10),v=c(1.5,3.1,NA,6.2,2,4.6))
p <- ggplot(z,aes(x,v)) + geom_point(colour="#E17044",size=3,na.rm=TRUE) + geom_hline(yintercept=c(2,3.1,5),colour="#3B283E",linetype=3,linewidth=.71) + labs(title="Measurements") + theme_bw()
print(p)
