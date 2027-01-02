library(ggplot2)
d <- data.frame(x=rep(c("A","C","B"),2),y=c(1,3,7,4,2,5),g=rep(c("first","second"),each=3))
p <- ggplot(d, aes(y, weight=y,fill=g)) + geom_bar(position="fill") + scale_y_continuous(labels=scales::percent)
print(p)
