library(ggplot2)
d <- data.frame(x=rep(c("A","C","B"),2),y=c(1,3,7,4,2,5),g=rep(c("first","second"),each=3))
p <- ggplot(d, aes(y,fill=g)) + geom_histogram(breaks=c(0,2,5,7),position="fill",colour="grey50")
print(p)
