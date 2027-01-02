library(ggplot2)
d <- data.frame(k="A",v=c(-2,.5,1,1.2465,1.31,4))
p <- ggplot(d,aes(k,v)) + geom_boxplot(colour="#19506C") +
  scale_y_continuous(limits=c(-3,5)) + theme_bw() + coord_flip()
print(p)
