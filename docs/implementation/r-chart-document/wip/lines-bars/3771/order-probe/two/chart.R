library(ggplot2)
d <- data.frame(t = c(1,1,2,2), y = c(3,3,5,5), id = c("A","B","B","A"))
p <- ggplot(d, aes(t, y, colour=id)) + geom_point(size=5) +
  scale_colour_manual(values=c(A="#CF4828", B="#246CB5"))
print(p)
