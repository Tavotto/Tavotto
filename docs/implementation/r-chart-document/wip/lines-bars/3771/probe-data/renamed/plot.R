library(ggplot2)
d <- data.frame(site=factor(c("North","East","South","East"),levels=c("North","South","East","West")), y=c(2,1,3,5))
p <- ggplot(d,aes(site,y)) + geom_point() + scale_x_discrete(breaks=c("East","North"),labels=c("Harbour","North gate"))
print(p)
