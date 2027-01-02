library(ggplot2)
d <- data.frame(cat = rep(c("A", "B", "C"), 2), group = rep(c("ctrl", "treat"), each = 3),
                value = c(3.1, 4.2, 2.0, 5.0, 6.2, 3.3))
p <- ggplot(d, aes(cat, value, fill = group)) + geom_col(position = "dodge") + scale_x_discrete(labels=expression(x^g,y^{italic(y)},z^beta))
print(p)
