library(ggplot2)
d <- data.frame(cat = rep(c("A", "B", "C"), 2), group = rep(c("ctrl", "treat"), each = 3),
                value = c(3.1, 4.2, 2.0, 5.0, 6.2, 3.3))
p <- ggplot(d, aes(cat, value, fill = group)) + geom_col(position = "dodge") + scale_y_continuous(sec.axis=dup_axis(name=expression(CO[2]), breaks=1:3,labels=expression(x[1],x[2],x[3])))
print(p)
