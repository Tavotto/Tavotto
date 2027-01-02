library(ggplot2)
d <- data.frame(x=c(0,1,3,10), y=c(2,5,7,3))
p <- ggplot(d,aes(x,y)) + geom_point() + scale_x_log10()
print(p)
