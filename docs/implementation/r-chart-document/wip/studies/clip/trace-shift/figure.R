library(ggplot2)
d <- data.frame(t=c(-3,-9,2,4,1,-1,8,5,9,13), z=c(1,-2,-2,2,-1,0,-5,NA,2,4))
fig <- ggplot(d,aes(t,z)) + geom_line(na.rm=TRUE,linewidth=.78,colour="#2D728F") +
  coord_cartesian(xlim=c(-4,9),ylim=c(-3,3)) +
  labs(x="Visit",y="Change",title="Response") + theme_bw()
print(fig)
