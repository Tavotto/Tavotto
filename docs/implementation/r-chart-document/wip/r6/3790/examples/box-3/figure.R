suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(side=rep(c("east","west"),each=6), y=c(-3,1,1,1,1,9,2,2,2,2,2,2))
p <- ggplot(d,aes(side,y)) +
    geom_boxplot(fill="#487D85",colour="#314851",outlier.shape=NA) +
    theme_classic() + labs(y="Depth",x="Site")
print(p)
