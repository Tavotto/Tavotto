suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(cell=c(1,2,3,4,4,4,5,6,7,8),v=c(1,-2,-1,0,0,.1,4,2,2,3))
p <- ggplot(d,aes(cell,v)) + geom_point(colour="#293A68",size=2.9) +
    geom_vline(xintercept=3.5,colour="#33778A") +
    annotate("text",x=2.7,y=2.3,label="Phase A",colour="#416967",fontface="italic") +
    theme_minimal()
print(p)
