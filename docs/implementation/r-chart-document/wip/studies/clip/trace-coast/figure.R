library(ggplot2)
d <- data.frame(x=c(-14,-8,-2,4,13,12,3,-12,0,2,8,13),
                y=c(-4,1,6,1,3,7,6,4,2,-3,-1,4))
fig <- ggplot(d, aes(x,y)) + geom_path(linewidth=.9,colour="#197278",linetype="dashed",alpha=.6) +
  coord_cartesian(xlim=c(-4,8), ylim=c(-3,6)) + labs(x="Time",y="Signal",title="Window focus") +
  theme_bw()
print(fig)
