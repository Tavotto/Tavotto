suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(t=seq(0,6),m=c(-1,1,0,4,2,2,3.4))
p <- ggplot(d,aes(t,m)) + geom_area(colour="#498260", fill="#84AE93",alpha=.71,position="identity",stat="identity") +
    geom_point(colour="#314E50",size=2) + coord_flip() + theme_bw()
print(p)
