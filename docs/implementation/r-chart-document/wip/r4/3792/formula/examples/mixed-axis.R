library(ggplot2)
d <- data.frame(x = 1:3, y = c(1, 2, 5))
p <- ggplot(d, aes(x, y)) + geom_point() +
  scale_x_continuous(breaks = 1:3, labels = expression(x[1], x^2, x[3]))
print(p)
