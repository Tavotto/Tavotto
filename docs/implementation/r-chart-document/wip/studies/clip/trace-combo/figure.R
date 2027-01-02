library(ggplot2)
d <- data.frame(day=c(-2,1,3,6,7,9,12,14),result=c(3,1,4,7,6,3,4,9))
fig <- ggplot(d,aes(day,result)) + geom_step(direction="vh",linewidth=.8,colour="#425476") +
 geom_point(size=3.8, shape=4, stroke=.95, colour="#D56D31") +
 coord_cartesian(xlim=c(0,11),ylim=c(.5,7.5),expand=FALSE) +
 labs(title="Thresholds",y="Count",x="Day") + theme_classic()
print(fig)
