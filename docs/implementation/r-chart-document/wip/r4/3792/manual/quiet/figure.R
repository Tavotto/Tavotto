library(ggplot2)
d <- data.frame(hour=c(0,1,2,3,5,8,13,16,18,21),rise=c(-1.2,.4,.18,NA,1.6,1.7,3.4,.7,-.8,-.24))
p <- ggplot(d,aes(hour,rise)) + geom_point(size=3,na.rm=TRUE,colour="#345D7C") +
   scale_x_continuous(sec.axis=dup_axis(name="Time (h)")) +
   scale_y_continuous(sec.axis=dup_axis(name="Tide")) +
   theme_dark() + theme(axis.text.x.top=element_blank(),axis.ticks.x.top=element_blank(),
                        axis.text.y.right=element_blank(),axis.ticks.length.y.right=unit(7,"pt"))
pdf.options(width = 6, height = 3.75)
print(p)
