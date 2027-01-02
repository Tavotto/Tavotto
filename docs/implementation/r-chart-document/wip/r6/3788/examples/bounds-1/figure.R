suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(month=1:9, rate=c(2.1,2.15,1.1,1.13,NA,-.5,-1.6,-1.5,.9))
p <- ggplot(d,aes(month,rate)) +
    geom_ribbon(aes(ymin=rate-.45,ymax=rate+1.2),fill="#78A9C5",alpha=.35,colour="#375A65") +
    geom_line(colour="#143556",linewidth=.75) +
    labs(title="Variation", y="Net rate") + theme_classic()
print(p)
