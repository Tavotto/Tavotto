library(ggplot2)
d <- data.frame(t=c(0,7,5,16,13,-1,-1,0), z=c(1,9,6,2,4,2,6,4))
fig <- ggplot(d,aes(t,z)) + geom_path(colour="#315787",linewidth=.8) +
  coord_cartesian(xlim=c(1,11),ylim=c(2.8,7)) + theme_minimal() +
  labs(title="Tracking", x="t", y="Displacement")
print(fig)
