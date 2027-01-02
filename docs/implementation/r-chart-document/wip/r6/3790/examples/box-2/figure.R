suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(arm=rep(c('run_$%', 'run_"%'),each=8), y=c(-3,1,2,3,4,5,10,13,1,3,4,4,6,7,8,8))
p <- ggplot(d,aes(arm,y)) +
    geom_boxplot(coef=.55,fill="bisque",colour="#49556F",outlier.colour="#D7413B",outlier.size=3, outlier.shape=16) +
    theme_minimal()+labs(x="Run",y="Gain")
ggsave("wide.svg", p, width=6.25, height=3.8, units="in")
