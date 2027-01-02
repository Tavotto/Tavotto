library(ggplot2)
d <- data.frame(x=c(-6,-2,0,1,2,3.1,4,5,6,8,10.4,17),y=c(3,-2,0,2,3,9,1,5,4,0,7,-2))
fig <- ggplot(d,aes(x,y)) + geom_step(colour="#4E7496",linewidth=.9,direction="mid",
  linetype="dotted") +
  coord_cartesian(xlim=c(-1,8.5),ylim=c(-.6,6)) + theme_bw() +
  labs(x="Time",y="Output",title="State changes  /  mid")
print(fig)
