library(ggplot2)
set.seed(475)
z <- data.frame(x=c(.5,2,5,20,70),y=c(-3.2,1,2,1,-3.2))

fig <- ggplot(z,aes(x,y)) + geom_point() +
 annotate("segment",x=30,xend=30.9,y=.3,yend=.315,colour="#82461D",linewidth=.7,
 arrow=grid::arrow(ends="both",length=grid::unit(9,"mm"),type="closed")) + theme_bw() + labs(title="Endpoints")
print(fig)
