library(ggplot2)
d <- data.frame(t = c(1,1,2,2), y = c(3,3,5,4), id = c("B","A","B","A"))
p <- ggplot(d, aes(t, y, colour=id)) + geom_line(linewidth=.8) + geom_point(size=5, alpha=.6) +
  scale_colour_manual(values=c(A="#CF4828", B="#246CB5"))
print(p)
