suppressPackageStartupMessages(library(ggplot2))
set.seed(745)
d <- data.frame(k=rep(c("A","B"),each=6), s=c(-2,-1,1,2,2,3,-2,1,1,2,2,3))
p <- ggplot(d,aes(k,s)) +
    geom_boxplot(outlier.shape=NA,fill="#E5CCA8",colour="#A05147",staplewidth=.4) +
    geom_point(position=position_jitter(width=.12,height=.03,seed=254),colour="#61506E",size=2,shape=15) +
    labs(title="Replicates",x="Level",y="Score") + theme_minimal()
print(p)
