library(ggplot2)
z <- data.frame(x=c(1,3,4,7,8,10),v=c(1.5,3.1,NA,6.2,2,4.6))
p <- ggplot(z,aes(x,v)) + geom_hline(yintercept=3.1,linewidth=2) + geom_point(colour="#E17044",size=3,na.rm=TRUE) + geom_vline(xintercept=3,linetype="dotted",alpha=.52) + labs(title="Measurements") + theme_bw()
print(p)
