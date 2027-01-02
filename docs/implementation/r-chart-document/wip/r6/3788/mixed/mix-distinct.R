library(ggplot2)
a <- c(-2.15,-2,-1.6,-1.6,-.5,.2,.6,1.1,3.3)
d <- data.frame(v=c(a, a[1:7]+.62, a[1:8]+.25),
      arm=factor(rep(c('B','A','C'),c(9,7,8)),levels=c('A','B','C')))

fig <- ggplot(d,aes(v,fill=arm)) +
 geom_histogram(aes(y=after_stat(density)),binwidth=.75,boundary=-.5,position="identity",alpha=.49) +
 geom_density(inherit.aes=FALSE,mapping=aes(x=v,colour=arm),n=96,alpha=.5,linewidth=.7) + theme_bw() + theme(legend.position="top") + labs(fill="Proportions", colour="Fits") + labs(title="Three samples",x="Distance",y="Density")
print(fig)
