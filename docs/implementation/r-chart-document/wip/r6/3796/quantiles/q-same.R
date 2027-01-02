library(ggplot2)
d <- data.frame(k="A",v=c(-3,-3,1:5,1,1,1,2,2,2,2))
p <- ggplot(d,aes(k,v)) + geom_violin(quantile.linetype="solid",alpha=.2)
print(p)
