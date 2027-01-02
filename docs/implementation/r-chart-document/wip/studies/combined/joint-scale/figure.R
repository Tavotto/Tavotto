library(ggplot2)
d <- data.frame(t=rep(0:6,2),y=c(1.3,1.8,1.5,3,4,4.5,5.2,1.3,1.5,2,3.8,4.1,4,5.6),
 g=rep(c("trial_A", "trial%B"),each=7))
p <- ggplot(d,aes(t,y)) + geom_smooth(aes(colour=g,fill=g),method="lm",formula=y~x, n=48) + geom_point(aes(colour=g)) + theme_bw() + labs(title="Yield",colour="Group",fill="Group") + theme(legend.position="bottom") + theme(legend.position="left")
print(p)
