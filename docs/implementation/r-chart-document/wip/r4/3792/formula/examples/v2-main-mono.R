library(ggplot2)
d <- data.frame(cat = rep(c("A", "B", "C"), 2), group = rep(c("ctrl", "treat"), each = 3),
                value = c(3.1, 4.2, 2.0, 5.0, 6.2, 3.3))
p <- ggplot(d, aes(cat, value, fill = group)) + geom_col(position = "dodge") + labs(title=expression(x[i]^2),x=expression(CO[2]),y=expression(x^"+")) + theme(text=element_text(family="mono"),plot.title=element_text(hjust=1))
print(p)
