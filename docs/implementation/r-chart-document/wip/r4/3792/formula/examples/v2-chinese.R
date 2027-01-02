library(ggplot2)
d <- data.frame(cat = rep(c("A", "B", "C"), 2), group = rep(c("ctrl", "treat"), each = 3),
                value = c(3.1, 4.2, 2.0, 5.0, 6.2, 3.3))
p <- ggplot(d, aes(cat, value, fill = group)) + geom_col(position = "dodge") + labs(title=expression("中文"*x^2),x=expression(plain(x)^bold(y)),y=expression(CO[2]),subtitle=expression(bold(A)*italic(y)))
print(p)
