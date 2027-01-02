library(ggplot2)
z <- data.frame(x=1:6, y=c(-2,-1.5,0,0.1,1.8,3))
fig <- ggplot(z, aes(x,y)) + geom_point(size=2.6, colour="#206764") +
 theme_classic() + labs(x="Index",y="Response") +
 labs(y=expression(x[1]^2),x=expression("Raw"~Delta)) + scale_y_continuous(position="right") + theme(axis.title.y.right=element_text(angle=270),axis.title.x=element_text(angle=12))
print(fig)
