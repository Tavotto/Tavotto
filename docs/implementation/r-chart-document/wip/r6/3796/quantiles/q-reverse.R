library(ggplot2)

d <- data.frame(trial=rep(c("A","B"), c(7,8)), v=c(1,2,4,4,5,6,22,1,1,2,4,5,6,8,NA))
p <- ggplot(d,aes(trial,v)) +
geom_violin(quantile.linetype="dotted",quantile.colour="#125F88",quantile.linewidth=1.1,alpha=.35) + coord_flip() + scale_y_reverse()
print(p)
