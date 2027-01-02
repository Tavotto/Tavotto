library(ggplot2)

x <- rep(1:8,3)
g <- rep(c("first","second","third"),each=8)
y <- x+c(1,4,1,3,0,2,3,-1)+rep(c(1,4,7),each=8)
d <- data.frame(x,y,v=y+c(.6,1,0,.2),g)
p <- ggplot(d,
aes(v,fill=g)) +
geom_histogram(aes(y=after_stat(density)),bins=6,position="identity",alpha=.4) +
geom_density(aes(x=v,colour=g),inherit.aes=FALSE,n=32,alpha=.5) +
scale_fill_manual(values=c("#9374B5","#38B773","#D43147"),guide=guide_legend(reverse=TRUE)) +
scale_colour_manual(values=c("#311D4F","#247358","#940F2B"),guide=guide_legend(reverse=TRUE))
p <- p + theme(legend.position="bottom")
print(p)
