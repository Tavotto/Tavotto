library(ggplot2)
d <- data.frame(x=c("D","A"),y=c(3,6))
p <- ggplot(d,aes(x,y)) + geom_col(fill="#DEE5BB") +
     geom_pointrange(aes(y=y-.8,ymin=y-1.4,ymax=y+.5),colour="#2B6688",fill="#2B6688",
                     shape=21,size=1.2,linewidth=1.5,stroke=.5)
print(p)
