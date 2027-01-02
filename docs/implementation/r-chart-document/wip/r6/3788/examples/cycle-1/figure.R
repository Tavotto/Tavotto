suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(day=c(0,1,3,6,9,11), d=c(-1,2,5,2,NA,6))
p <- ggplot(d, aes(day,d)) +
    geom_hline(yintercept=1.2,colour="#798799",linetype="dotted") +
    geom_vline(xintercept=7,colour="#B67E3B",linetype="longdash") +
    geom_abline(intercept=-.8,slope=.55,colour="#27558A") +
    geom_segment(aes(xend=day,yend=1.2),colour="#747979",na.rm=TRUE) +
    geom_point(shape=16,size=3,colour="#A63E50",na.rm=TRUE) +
    annotate("text",x=8.75,y=5.4,label="Target") + theme_classic()
print(p)
