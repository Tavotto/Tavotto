library(ggplot2)
d <- data.frame(x=c(1,1,2,2),y=c(2,2,6,6),g=c("A","B","B","A"))
p <- ggplot(d, aes(x,y,colour=g)) + geom_line(linewidth=.8) + geom_point(size=4,alpha=.6) + scale_x_reverse() + scale_y_log10()
print(p)
