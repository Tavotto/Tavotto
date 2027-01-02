suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(group=rep(c("A","B"),c(8,14)), reading=c(-2,-2,-2,-2,1,2,3,4,-3,-3,1:5,1,1,1,2,2,2,2))
p <- ggplot(d, aes(group,reading)) +
    geom_violin(quantiles=c(.25,.5,.75),quantile.linetype="dashed",alpha=.48,
                fill="#9CCFA8",colour="#785556",linewidth=.82) +
    labs(x="Population",y="Level",title="同值的分位数") + theme_bw()
print(p)
