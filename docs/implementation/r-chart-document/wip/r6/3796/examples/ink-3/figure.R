suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(k=rep(c("up","down"),c(12,7)),v=c(-3,1,0,2,2,2,1,3,3,4,5,9,1,1,1,2,2,4,6),
                g=c(rep(c("D","T"),6),rep("T",7)))
p <- ggplot(d,aes(k,v,fill=g)) +
    geom_boxplot(staplewidth=.42,linetype="dotted",alpha=.63) +
    labs(x="Trend",y="Yield",fill="Arm") + coord_flip() + theme_classic()
print(p)
