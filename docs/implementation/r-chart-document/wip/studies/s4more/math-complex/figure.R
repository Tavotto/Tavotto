library(ggplot2)
z <- data.frame(x=1:6, y=c(-2,-1.5,0,0.1,1.8,3))
fig <- ggplot(z, aes(x,y)) + geom_point(size=2.6, colour="#206764") +
 theme_classic() + labs(x="Index",y="Response") +
 labs(title=expression("Model"~alpha[0]+lambda[2]),y=expression(P[O[2]]),x=expression(t~"(h)"))
print(fig)
