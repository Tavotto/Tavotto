library(ggplot2)
d <- data.frame(hour=c(0,1,2,3,5,8,13,16,18,21),rise=c(-1.2,.4,.18,NA,1.6,1.7,3.4,.7,-.8,-.24))
p <- ggplot(d,aes(hour,rise)) + geom_point(size=3,na.rm=TRUE,colour="#345D7C") +
   scale_x_continuous(position="top",name="Hours since high tide") +
   theme_classic() + theme(axis.ticks.length=unit(-.13,"in"),axis.text.x=element_text(angle=40,hjust=0)) +
   labs(title="Harbour A",y="Water level")
pdf.options(width = 5.75, height = 3.6)
print(p)
