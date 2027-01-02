library(ggplot2)
d <- data.frame(arm=c("p","q","r"),v=c(4,-2,3))
p <- ggplot(d,aes(arm,v)) + geom_col() + geom_crossbar(aes(ymin=v-.35,ymax=v+.42),width=.35,fill="white",middle.linewidth=1.4)
print(p)
