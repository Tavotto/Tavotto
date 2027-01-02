library(ggplot2)
z <- data.frame(x=197, y=20, xend=187, yend=20)
p <- ggplot(z, aes(x,y,xend=xend,yend=yend)) +
  geom_segment(colour="#006699", linetype="dashed", linewidth=.703, alpha=.7,
               arrow=grid::arrow(angle=20,length=grid::unit(2.1,"cm"),type="open")) +
  coord_cartesian(xlim=c(0,200), ylim=c(0,40), expand=FALSE) + theme_classic()
print(p)
