suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(v=c(-.8,0,.5,.6,1.5,2,3,4.6,5.4,5,6,6.2,7.4,8.6))
p <- ggplot(d,aes(v)) + geom_density(adjust=.72,colour="#6A2A49",linewidth=1.1) +
    coord_flip() +theme_bw()
print(p)
