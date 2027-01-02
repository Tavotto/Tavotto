library(ggplot2)
d <- data.frame(x=1:2,y=c(3,6))
p <- ggplot(d,aes(x,y)) + geom_point(shape=21,stroke=0,fill=NA,colour="#2B6688",size=4,alpha=.5)
print(p)
