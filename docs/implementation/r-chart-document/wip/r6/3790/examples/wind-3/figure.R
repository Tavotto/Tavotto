suppressPackageStartupMessages(library(ggplot2))
set.seed(353)
d <- data.frame(time=rep(c(1,2,3,4),3),v=c(-2,1,3,4,-2,1,3,4,-2,2,3,4))
p <- ggplot(d,aes(time,v)) +
    geom_jitter(width=.22,height=.17,size=2.7,colour="#9F6A46") +
    geom_point(position=position_jitter(width=.16,height=.19,seed=NULL),colour="#384687",size=2.7) +
    labs(x="Week", y="Change") + theme_minimal()
ggsave("wide.svg", p, width=5.8, height=4.0, units="in")
