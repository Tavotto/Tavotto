library(ggplot2)
d <- data.frame(site=factor(c("North","East","South","East"),levels=c("North","South","East","West")), y=c(2,1,3,5))
p <- ggplot(d,aes(site,y)) + geom_point() + scale_x_discrete(drop=FALSE,breaks=c("West","East","North"))
print(p)
