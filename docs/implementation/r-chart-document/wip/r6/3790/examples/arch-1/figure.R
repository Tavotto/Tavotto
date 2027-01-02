suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(group=rep(c("low","high"),c(8,12)), score=c(-3,-2,1,1,1,2,3,4,-4,-1,0,0,2,2,3,3,3,5,6,8))
p <- ggplot(d,aes(group,score)) +
    geom_violin(scale="count",trim=FALSE,fill="#618BC4",colour="#233B6A",alpha=.5) +
    labs(x="Dose",y="Score") + theme_bw()
print(p)
