library(ggplot2)
d <- data.frame(v=c(-3.25,-2.1,-2.1,-1.8,-1.6,-1.3,-.42,-.3,.6,.9,.93,1.2,2.2,2.8,4.1,4.1))

fig <- ggplot(d,aes(v)) +
 geom_histogram(aes(y=after_stat(density)),breaks=c(-4,-2.5,-1,-.5,0,2,3,5),fill="#1A6C83",alpha=.7) +
 geom_density(n=64,position="identity",colour="#D34456",linewidth=.9,alpha=.58) +
 theme_classic() + labs(x="Reading",y="Density",title="Sample spread")
print(fig)
