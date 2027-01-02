library(ggplot2)
set.seed(475)
z <- data.frame(x=c(.5,2,5,20,70),y=c(-3.2,1,2,1,-3.2))

fig <- ggplot(z,aes(x,y)) + geom_point() +
 annotate("segment",x=5,xend=5,y=2,yend=2,colour="#7B3770",linewidth=.9,
 arrow=grid::arrow(length=grid::unit(6,"mm"),type="closed")) + theme_bw() + labs(title="Zero distance")
print(fig)
