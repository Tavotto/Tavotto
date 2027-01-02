suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(t=c(1,2,3,4,6,1,2,3,4,5,6),v=c(1,1,2,1,3,1,0,4,4,3,2),g=rep(c("A","B"),c(5,6)))
p <- ggplot(d,aes(t,v,fill=g)) +
    geom_area(alpha=.55,colour="#293A40",linewidth=.48) +
    geom_hline(yintercept=2,colour="#712F47",linewidth=.8,linetype="dotted") +
    coord_flip()+theme_classic()
print(p)
