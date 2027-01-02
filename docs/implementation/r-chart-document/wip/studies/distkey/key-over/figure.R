library(ggplot2)
set.seed(993)
g <- rep(c("F","A","C"),times=c(11,10,9))
z <- data.frame(g=factor(g,levels=c("F","A","C")),
 v=c(-8,-1,-.4,.1,.1,.2,.4,.7,1,2,10,-1,0,.2,.4,.6,.8,1,1.2,2,2.3,3,NA,-2,-1,.7,-.1,.4,0,-3))
p <- ggplot(z,aes(g,v)) + geom_boxplot(outlier.shape=NA,na.rm=TRUE) + geom_jitter(aes(colour=g),na.rm=TRUE,size=2.4,width=.17,height=.04) + labs(title="Measurements") + theme_bw() + theme(legend.position="bottom")
print(p)
