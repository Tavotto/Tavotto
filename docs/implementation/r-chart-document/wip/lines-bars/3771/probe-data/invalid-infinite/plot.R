library(ggplot2)
p <- ggplot(data.frame(x=1:4,y=c(1,2,Inf,4)),aes(x,y)) + geom_point()
print(p)
