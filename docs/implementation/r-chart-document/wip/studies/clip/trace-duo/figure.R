library(ggplot2)
d <- data.frame(t=rep(c(-8,1,2,4,6,7,9),2),
  y=c(3,1,2,7,4,5,6,-2,1,2,4,9,2,12),arm=rep(c('A_$%', 'B_"'),each=7))
fig <- ggplot(d,aes(t,y,colour=arm)) + geom_line(linewidth=.68) + geom_point(size=2.8) +
  scale_colour_manual(values=c("#166D78","#CC702A")) +
  coord_cartesian(xlim=c(0,10),ylim=c(0,8)) + labs(title="Responses",x="Day",y="Score") +
  theme_bw()
print(fig)
