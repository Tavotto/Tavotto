library(ggplot2)
d <- data.frame(cat = rep(c("A", "B", "C"), 2), group = rep(c("ctrl", "treat"), each = 3),
                value = c(3.1, 4.2, 2.0, 5.0, 6.2, 3.3))
p <- ggplot(d, aes(cat, value, fill = group)) + geom_col(position = "dodge") + labs(x=expression(x[i]^2), y=expression(y^g), title=expression(x^n), subtitle=expression(x^"+"), caption=expression("H"[2]*"O"))
print(p)
