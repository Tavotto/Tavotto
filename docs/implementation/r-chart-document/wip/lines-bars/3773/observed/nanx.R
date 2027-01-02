library(ggplot2)
d <- data.frame(x=rep(c("A","C","B"),2),y=c(1,3,7,4,2,5),g=rep(c("first","second"),each=3))
p <- ggplot(data.frame(x=c(NA,"A","B"), y=c(1,3,4)),aes(x,y)) + geom_col()
print(p)
