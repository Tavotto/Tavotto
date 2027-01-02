library(ggplot2)
d <- data.frame(x=c(1,2,3,1,2,3), y=c(2,5,3,2,5,3), id=rep(c("A","B"),each=3))
p <- ggplot(d, aes(x,y,colour=id)) + geom_point(size=3)
print(p)
