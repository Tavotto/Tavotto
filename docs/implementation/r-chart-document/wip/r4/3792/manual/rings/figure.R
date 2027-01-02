library(ggplot2)
d <- data.frame(hour=c(0,1,2,3,5,8,13,16,18,21),rise=c(-1.2,.4,.18,NA,1.6,1.7,3.4,.7,-.8,-.24))
p <- ggplot(d,aes(hour,rise)) + geom_point(size=3,na.rm=TRUE,colour="#345D7C") +
    scale_x_continuous(name="Schedule",breaks=c(0,3,6,12,18),
      labels=c("Start","3\nh","6\nh","Noon","6\npm")) +
    labs(title="Day 3",y="Residual") + theme_minimal()
pdf.options(width = 6.15, height = 3.35)
print(p)
