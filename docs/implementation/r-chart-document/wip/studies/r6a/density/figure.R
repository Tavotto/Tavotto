library(ggplot2)
d <- data.frame(x=c(-4.2,-2.3,-2.1,-1,0,NA,1,3.9,4.8,5,5.1,5.1,5.2,5.3))
p <- ggplot(d,aes(x)) + geom_density(fill="#499273",colour="#31534F",alpha=.63,bw=.63,na.rm=TRUE) + labs(title="Measurements") + theme_bw()
print(p)
