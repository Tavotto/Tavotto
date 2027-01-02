library(ggplot2)
d <- data.frame(t=c(.001,.3,1,4,10,21,29,40,164,2000), z=c(.1,.4,1,2,8,4,3,9,5,21))
fig <- ggplot(d,aes(t,z)) + geom_line(colour="#21645E",linetype="dashed",linewidth=.78) +
  scale_x_log10() + scale_y_reverse() + coord_cartesian(xlim=c(1,96),ylim=c(0,10)) +
  theme_bw() + labs(x="Rate", y="Delay", title="Latency by rate")
print(fig)
