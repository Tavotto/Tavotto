library(ggplot2)
d <- data.frame(x=c(17,10,5,2,-8,NA,3,-3,2,7,11,13,17),
                y=c(5,3,6,2,2,NA,-8,7,6,9,7,4,-4))
fig <- ggplot(d,aes(x,y,group=1)) + geom_path(linewidth=.77,colour="#B14C38",lineend="round",
                          linetype="dotdash",na.rm=TRUE) +
   coord_cartesian(xlim=c(0,10),ylim=c(0,10)) + theme_classic() +
   labs(title="Sample track",x="Axis 1", y="Axis 2")
print(fig)
