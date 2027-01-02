library(ggplot2)
d <- data.frame(x=c(1,1,2,2), y=c(3,3,5,5), g=c("A","B","B","A"))
p <- ggplot(d, aes(x,y,colour=g)) + geom_point(size=6, alpha=.6, show.legend=FALSE) +
  scale_x_continuous(expand=expansion(mult=0)) + scale_y_continuous(expand=expansion(mult=0)) +
  coord_cartesian(clip="off") + scale_colour_manual(values=c(A="#CF4828", B="#246CB5"))
print(p)
