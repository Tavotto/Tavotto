library(ggplot2)
d <- data.frame(x=-12:13)
d$y <- 2.4*sin(.9*d$x) + .8*cos(1.2*d$x)
fig <- ggplot(d,aes(x,y)) + geom_line(colour="#485692",linewidth=.89) +
  coord_cartesian(xlim=c(-7,7.2),ylim=c(-2,2.4)) + theme_bw(base_size=11) +
  labs(x="Time",y="Reading",title="Amplitude")
print(fig)
