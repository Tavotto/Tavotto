library(ggplot2)
d <- data.frame(hour=c(0,1,2,3,5,8,13,16,18,21),rise=c(-1.2,.4,.18,NA,1.6,1.7,3.4,.7,-.8,-.24))
p <- ggplot(d,aes(hour,rise)) + geom_point(size=3,na.rm=TRUE,colour="#345D7C") +
   scale_y_continuous(name="Residual (m)", position="right",
     sec.axis=sec_axis(~.*100,name="Residual (cm)",breaks=c(-100,-20,20,150,240,320))) +
   scale_x_continuous(name="Day 1, UTC",position="top",breaks=c(0,6,12,18),
     sec.axis=sec_axis(~.+2,name="Local hour",breaks=seq(3,22,by=3))) +
   theme_bw() + labs(title="Tide observations")
pdf.options(width = 6.8, height = 4.25)
print(p)
