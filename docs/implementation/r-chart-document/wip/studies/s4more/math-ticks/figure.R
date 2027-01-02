library(ggplot2)
z <- data.frame(x=1:6, y=c(-2,-1.5,0,0.1,1.8,3))
fig <- ggplot(z, aes(x,y)) + geom_point(size=2.6, colour="#206764") +
 theme_classic() + labs(x="Index",y="Response") +
 scale_x_continuous(breaks=1:6,labels=expression(10^{-2},-1,10^0,10^0,10^1,10^2)) + theme(axis.text.x=element_text(angle=33,hjust=1))
print(fig)
