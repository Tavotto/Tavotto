library(ggplot2)
d <- data.frame(arm=c("p","q","r"),v=c(4,-2,3))
p <- ggplot(d,aes(arm,v)) + geom_col() + geom_pointrange(aes(ymin=v-.35,ymax=v+.42),colour='#274367') + geom_point(aes(y=v/2),colour='#274367',size=2)
print(p)
