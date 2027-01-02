library(ggplot2)
d <- data.frame(hour=c(0,1,2,3,5,8,13,16,18,21),rise=c(-1.2,.4,.18,NA,1.6,1.7,3.4,.7,-.8,-.24))
p <- ggplot(d,aes(hour,rise)) + geom_point(size=3,na.rm=TRUE,colour="#345D7C") +
  scale_y_reverse(name="Depth\n(m)",breaks=c(-1,0,1,2,3),
     sec.axis=sec_axis(~.*3.281,name="Depth\n(ft)",breaks=c(-3,0,3,6,9))) +
  labs(title="Station R",x="Time\n(h)") + theme_bw() +
  theme(axis.title.x=element_text(lineheight=1.45),axis.text.y=element_text(angle=-58,hjust=1))
pdf.options(width = 5.7, height = 4.3)
print(p)
