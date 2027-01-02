library(ggplot2)
d <- data.frame(x=1:3,y=c(1,2,5))
p <- ggplot(d, aes(x,y)) + geom_point() +
  scale_y_continuous(sec.axis=dup_axis()) +
  theme_bw() + theme(axis.ticks.y.right=element_blank(),axis.ticks.length.y=grid::unit(-2,"pt"))
print(p)
