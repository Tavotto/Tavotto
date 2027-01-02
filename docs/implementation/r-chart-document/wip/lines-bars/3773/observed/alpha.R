library(ggplot2)
d <- data.frame(v=c(1,2,2,4,6,1,2,5,5,6),g=rep(c("one","two"),each=5))
p <- ggplot(d, aes(v,fill=g)) + geom_histogram(position="identity",binwidth=2,boundary=0,alpha=.5)
print(p)
