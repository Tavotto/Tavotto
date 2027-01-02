library(ggplot2)
d <- data.frame(t=c(-4,-2,-.2,1,2.8,3.9), v=c(-2,1.7,1,3,-3,2))
fig <- ggplot(d,aes(t,v)) +
 annotate("rect",xmin=1.25,xmax=3.25,ymin=-1.5,ymax=Inf,fill="#CB8534",alpha=.56) +
 geom_line(colour="#253D64",linewidth=.73) + geom_point(colour="#253D64",size=2.7) +
 coord_cartesian(xlim=c(-8,13),ylim=c(-9,11),expand=FALSE) +
 theme_bw() + labs(x="Time",y="Score",title="Study window")
print(fig)
