library(ggplot2)
z <- data.frame(x=c(1,2,4,5,7,8,9),y=c(3,-2,1.1,NA,1,1.1,3),w=c(.4,.2,.8,.5,.14,.2,.5))
p <- ggplot(z,aes(x,y)) + geom_area(fill="#9F6D40",colour="#843E34",linewidth=.63,na.rm=TRUE) + labs(title="Measurements") + theme_bw()
print(p)
