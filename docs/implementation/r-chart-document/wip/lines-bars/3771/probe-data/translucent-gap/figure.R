library(ggplot2)
d <- data.frame(x=c(1,3,NA,1,3),y=c(1,3,NA,1,3))
p <- ggplot(d, aes(x,y,group=1)) + geom_path(colour="#0044EE", alpha=.5, linewidth=3)
print(p)
