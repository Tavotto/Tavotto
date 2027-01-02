library(ggplot2)
d <- data.frame(t=rep(0:6,2),y=c(1.3,1.8,1.5,3,4,4.5,5.2,1.3,1.5,2,3.8,4.1,4,5.6),
 g=rep(c("trial_A", "trial%B"),each=7))
p <- ggplot(d,aes(t,y)) + geom_point(aes(colour=g),size=2.2) + annotate("segment",x=c(0,4),y=c(1,2),xend=c(2,6),yend=c(3.5,1),colour="#628228") + annotate("text",x=4,y=1.5,label="hot spot") + theme_bw() + labs(title="Yield",colour="Group",fill="Group") + theme(legend.position="bottom") + guides(colour="none")
print(p)
