suppressPackageStartupMessages(library(ggplot2))
set.seed(997)
d <- data.frame(study=rep(c('A_%$', 'B_"', 'C'),each=4),change=c(-1,-1,0,2,0,0,1,2,1,1,1,2))
p <- ggplot(d,aes(study,change)) +
    geom_point(position=position_jitter(width=.2,height=.12,seed=144L),shape=17,colour="#7B3344",size=3) +
    theme_classic()+labs(x="Trial",y="Residual")
print(p)
