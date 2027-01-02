library(ggplot2)
d <- data.frame(t=rep(0:6,2),y=c(1.3,1.8,1.5,3,4,4.5,5.2,1.3,1.5,2,3.8,4.1,4,5.6),
 g=rep(c("trial_A", "trial%B"),each=7))
d <- d[order(d$t,d$g,decreasing=TRUE), ]
p <- ggplot(d,aes(t,y)) + geom_ribbon(data=subset(d,g=="trial_A"),aes(ymin=y-.4,ymax=y+.7),fill="#B799C3",alpha=.42) + geom_point(aes(colour=g),size=3.2) + theme_bw() + labs(title="Yield",colour="Group",fill="Group") + theme(legend.position="bottom")
print(p)
