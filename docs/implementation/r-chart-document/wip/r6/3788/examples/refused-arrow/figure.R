suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=1:3,y=3:1)
p <- ggplot(d,aes(x,y)) + geom_segment(aes(xend=x+.7,yend=1),arrow=grid::arrow(type="closed"))
print(p)
