library(ggplot2)
d <- data.frame(k="A",v=c(-2,-2,-2,-2,1,2,3,4))
p <- ggplot(d,aes(v,k)) + geom_violin(quantile.linetype="dashed",alpha=.4,quantiles=c(.25,.5,.75),colour="#AB1234")
print(p)
