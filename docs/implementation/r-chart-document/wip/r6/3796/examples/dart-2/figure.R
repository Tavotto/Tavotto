suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=seq(1,8),v=c(1,3,1,0,-1,2,3,2))
p <- ggplot(d,aes(x,v)) +
    geom_area(fill="#A86732",alpha=.59) +
    annotate("segment", x=1.35,y=2.6,xend=5.8,yend=2.6,colour="#814955",
      arrow=grid::arrow(ends="both",type="closed",length=grid::unit(.14,"inches"))) +
    theme_bw()
print(p)
