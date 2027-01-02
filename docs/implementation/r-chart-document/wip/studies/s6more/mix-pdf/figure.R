library(ggplot2)
d <- data.frame(v=c(-3.25,-2.1,-2.1,-1.8,-1.6,-1.3,-.42,-.3,.6,.9,.93,1.2,2.2,2.8,4.1,4.1))

fig <- ggplot(d,aes(v)) +
 geom_histogram(aes(y=after_stat(density)),binwidth=.85,boundary=-.5,colour="#FFFFFE",fill="#B4B58B") +
 geom_density(n=128,adjust=.8,alpha=.31,colour="#4C235F",fill="#DB753A",linewidth=.8) +
 theme_bw() + labs(x="Reading",y="Density",title="Calibration")
print(fig)
