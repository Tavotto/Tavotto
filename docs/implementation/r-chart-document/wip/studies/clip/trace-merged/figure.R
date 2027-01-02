library(ggplot2)
d <- data.frame(x=c(-4,2,3,4,7,9,14),y=c(-8,3,2,3,8,9,4))
fig <- ggplot(d,aes(x,y)) + geom_line(colour="#347577",linewidth=1.1) +
 geom_point(size=3,shape=21,colour="#347577",fill="#E6AE45",stroke=.85) +
 coord_cartesian(xlim=c(1,10),ylim=c(1,7)) +
 labs(title="Projection",x="Distance",y="Depth") + theme_bw()
print(fig)
