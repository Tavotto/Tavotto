library(ggplot2)
z <- data.frame(x=c(1,2,4,5,7,8,9),y=c(3,-2,1.1,NA,1,1.1,3),w=c(.4,.2,.8,.5,.14,.2,.5))
p <- ggplot(z,aes(x,y)) + geom_ribbon(aes(ymin=y-w,ymax=y+w),fill="#348B82",alpha=.56,na.rm=TRUE) + geom_line(na.rm=TRUE,colour="#15113C") + labs(title="Measurements") + theme_bw()
print(p)
