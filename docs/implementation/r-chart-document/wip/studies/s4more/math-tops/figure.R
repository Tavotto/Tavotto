library(ggplot2)
z <- data.frame(x=1:6, y=c(-2,-1.5,0,0.1,1.8,3))
fig <- ggplot(z, aes(x,y)) + geom_point(size=2.6, colour="#206764") +
 theme_classic() + labs(x="Index",y="Response") +
 scale_x_continuous(position="top",breaks=c(1,3,6),labels=expression(t[0],t[1],t[2])) + labs(y=expression("Ratio"~k[t]))
print(fig)
