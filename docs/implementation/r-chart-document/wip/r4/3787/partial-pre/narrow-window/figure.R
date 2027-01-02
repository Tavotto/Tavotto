library(ggplot2)
d <- data.frame(hour=c(0,1,5,6,8,13,17,20), depth=c(-.35,.6,.8,.78,NA,-.5,1.2,.3))
p <- ggplot(d, aes(hour,depth)) + geom_point(size=2.6,na.rm=TRUE) +
    labs(title="Shore level",x="UTC", y="m") + theme_bw()
pdf.options(width=5.9,height=3.62)
print(p)
