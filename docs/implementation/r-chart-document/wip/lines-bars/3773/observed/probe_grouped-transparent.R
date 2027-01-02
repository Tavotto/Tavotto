library(ggplot2)
d <- data.frame(x=rep(c("A","C","B"),2),y=c(1,3,7,4,2,5),g=rep(c("first","second"),each=3))
p <- ggplot(d, aes(y,fill=g)) + geom_histogram(position="identity",binwidth=1,alpha=.43,colour="grey20",linewidth=.45)
print(p)
