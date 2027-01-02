suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(k=rep(c("A","B","C"),each=9), y=c(-1,0,1,2,2,2,3,5,7,1,1,1,2,2,2,3,4,6,1,1,2,3,4,5,6,7,7))
p <- ggplot(d,aes(k,y)) +
    geom_violin(adjust=1.15,fill="#E1CFBE",colour="#572732") +
    theme_classic() + labs(title="Distribution",x="Site",y="Shift")
ggsave("wide.svg", p, width=6.6, height=4.25, units="in")
