library(ggplot2)
d <- data.frame(cat = rep(c("A", "B", "C"), 2), group = rep(c("ctrl", "treat"), each = 3),
                value = c(3.1, 4.2, 2.0, 5.0, 6.2, 3.3))
p <- ggplot(d, aes(cat, value, fill = group)) + geom_col(position = "dodge") + scale_x_discrete(labels=expression(x^g, y^n, z^"+")) + theme(axis.text.x=element_text(angle=46,hjust=1))
print(p)
