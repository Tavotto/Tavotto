suppressPackageStartupMessages(library(ggplot2))
p <- ggplot(data.frame(x=1:3,y=c(4,1,2)),aes(x,y)) +
      geom_path(arrow=grid::arrow(length=grid::unit(.25,"cm")))
print(p)
