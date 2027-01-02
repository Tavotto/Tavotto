suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(i=1:8,z=c(2.4,3,2,-1,2.5,5,NA,4))
p <- ggplot(d,aes(i,z)) +
  geom_point(size=2.7,colour="#194D71") +
  annotate("segment",x=2,y=3.4,xend=5.86,yend=4.96,
           colour="#873C74",arrow=grid::arrow(length=grid::unit(4,"mm"))) +
  annotate("text",x=1.85,y=3.6,label="Gain",colour="#873C74",fontface="italic") +
  theme_classic()
print(p)
