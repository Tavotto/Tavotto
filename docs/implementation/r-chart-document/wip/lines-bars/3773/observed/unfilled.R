library(ggplot2)
d <- data.frame(x=c("D","A"),y=c(-3,6))
p <- ggplot(d,aes(x,y)) + geom_col(fill=NA,colour="#283950")
print(p)
