library(ggplot2)
d <- data.frame(x=seq_len(12),y=c(2,-1,3,6,4,6,3,7,4,8,4,2),
 g=rep(c("raw",NA,"NA","wet"),3),tag=rep(c("A","B"),each=6))
p <- ggplot(d,aes(x,y,colour=g,shape=tag)) + geom_point(size=3.6) +
 scale_colour_discrete(na.value="#654362",breaks=c("wet","raw")) +
 labs(title="All groups",colour="Site",shape="Depot") + theme_bw() + theme(legend.position="none")
print(p)
