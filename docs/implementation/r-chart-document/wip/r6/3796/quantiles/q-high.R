library(ggplot2)

d <- data.frame(trial=rep(c("A","B"), c(7,8)), v=c(1,2,4,4,5,6,22,1,1,2,4,5,6,8,NA))
p <- ggplot(d,aes(trial,v)) +
geom_violin(quantile.linetype="solid",quantiles=seq(.01,.99,length.out=257))
print(p)
