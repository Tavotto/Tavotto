suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=c(1,2,3,5,10,30,70),y=c(1,4,2,8,5,3,2))
p <- ggplot(d,aes(x,y)) +
    geom_line(colour="#257968",linewidth=.8) +
    annotate("segment", x=5,y=7.8,xend=10,yend=3,colour="#216086",
      arrow=grid::arrow(ends="first",type="closed",length=grid::unit(9,"pt"))) +
    scale_x_log10() + theme_minimal()
ggsave("wide.svg", p, width=6.3, height=3.5, units="in")
