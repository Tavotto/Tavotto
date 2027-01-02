library(ggplot2)
set.seed(475)
z <- data.frame(x=c(.5,2,5,20,70),y=c(-3.2,1,2,1,-3.2))

fig <- ggplot(z,aes(x,y)) + geom_point(size=3.5,colour="#3C497B") +
 annotate('segment', x=1.3,xend=41.7,y=-2.9,yend=1.17,colour="#854715",linewidth=1.26,alpha=.42,
     arrow=grid::arrow(type="closed",ends="last",length=grid::unit(3.7,"mm"))) +
 theme_classic() + labs(title='Trend') + coord_flip()
print(fig)
