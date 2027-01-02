library(ggplot2)
d <- data.frame(arm=c("p","q","r"),v=c(4,-2,3))
p <- ggplot(d,aes(arm,v)) + geom_col() +
  geom_pointrange(aes(ymin=v-.35,ymax=v+.42),size=.68,linewidth=.62,colour="navy",shape=22,fill="white",alpha=.55)
print(p)
