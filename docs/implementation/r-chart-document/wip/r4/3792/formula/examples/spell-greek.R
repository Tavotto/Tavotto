library(ggplot2)
d <- data.frame(cat = rep(c("A", "B", "C"), 2), group = rep(c("ctrl", "treat"), each = 3),
                value = c(3.1, 4.2, 2.0, 5.0, 6.2, 3.3))
p <- ggplot(d, aes(cat, value, fill = group)) + geom_col(position = "dodge") + labs(title=expression(paste("Dose ",alpha^2)),x=expression(beta[3]),y=expression(gamma[1]^2)) + scale_fill_discrete(labels=expression(alpha,beta)) + theme(text=element_text(family="DejaVu Sans"))
print(p)
