suppressPackageStartupMessages(library(ggplot2))
p <- ggplot() + annotate("segment",x=0,y=0,xend=5,yend=2,
                          arrow=grid::arrow(length=grid::unit(.04,"npc")))
print(p)
