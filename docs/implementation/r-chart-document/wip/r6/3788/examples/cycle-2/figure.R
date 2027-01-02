suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(k=c(-4,-2,1,2,4), level=c(3,3.1,2,-1,1))
p <- ggplot(d,aes(k,level)) +
    annotate("rect",xmin=-3,xmax=2,ymin=0,ymax=2.5,fill="#AAC9DA",alpha=.48) +
    geom_segment(aes(xend=k+.25, yend=level-.57),colour="#505050",linewidth=.95) +
    geom_abline(slope=-.45,intercept=1.5,colour="#1C62A1",linetype="dashed") +
    geom_vline(xintercept=-.5,colour="#6C7238") +
    geom_hline(yintercept=0,colour="#A04B20",linetype="dotted") +
    annotate("point", x=.25,y=1.25,colour="#7F274C",size=4) +
    labs(x="Index", y="Residual",title="Differences") + theme_bw()
print(p)
