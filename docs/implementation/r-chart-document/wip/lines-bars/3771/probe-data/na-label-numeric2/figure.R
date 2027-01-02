library(ggplot2)
d <- data.frame(x=c(1, 2, 3), y=c(2, 3, 1))
p <- ggplot(d, aes(x,y)) + geom_line() +
   scale_x_continuous(breaks=1:3, labels=c("One", NA, "Three")) +
   scale_y_continuous(breaks=1:3, labels=c(NA, "Two", "Three"))
print(p)
