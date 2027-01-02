suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(day=1:10,y=c(-1,1,1.1,3,2,1,NA,-2,-1,2))
p <- ggplot(d,aes(day,y)) +
    annotate("rect",xmin=3,xmax=7,ymin=-Inf,ymax=Inf,fill="#F6BE7E",alpha=.4) +
    geom_area(na.rm=TRUE,fill="#94B9B9",colour="#135865",alpha=.68) +
    geom_hline(yintercept=0,colour="#7F4218",linetype="dotted") +
    labs(x="Day",y="Result") + theme_classic()
print(p)
