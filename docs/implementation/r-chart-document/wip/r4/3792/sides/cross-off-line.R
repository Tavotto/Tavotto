library(ggplot2)
d <- data.frame(x=1:3,y=c(1,2,3))
p <- ggplot(d,aes(x,y)) + geom_point(colour="#913572",size=2.5) + scale_x_continuous(sec.axis=dup_axis()) +
     scale_y_continuous(sec.axis=dup_axis()) +
     coord_cartesian(expand=FALSE, clip="off") +
     theme(
       axis.ticks.length=grid::unit(-6,"pt"),
       axis.ticks.x.bottom=element_line(colour="#d33128",linewidth=.65),
       axis.ticks.x.top=element_line(colour="#159856",linewidth=.65),
       axis.ticks.y.left=element_line(colour="#25369d",linewidth=.65),
       axis.ticks.y.right=element_line(colour="#e6820f",linewidth=.65),
       axis.line.y.right=element_line(colour="#9815b1",linewidth=1.1),panel.border=element_rect(colour="#0397a1",fill=NA,linewidth=.8))
print(p)
