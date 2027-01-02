suppressPackageStartupMessages(library(ggplot2))
p <- ggplot() + annotate("segment",x=1,y=2,xend=3,yend=4,linetype="dashed",
                          arrow=grid::arrow(type="closed",ends="both"))
print(p)
