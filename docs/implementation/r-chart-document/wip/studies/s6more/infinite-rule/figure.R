library(ggplot2)
z <- data.frame(t=c(-6,-4,-1,0,1,2,3,5,6,7,9,11),
 b=c(-1,2,.8,NA,NA,-2,0,NA,4,3,2,1),e=c(2,.8,.2,.1,1,1,2,1,1.5,2,1,.8))
p <- ggplot(z,aes(t,b)) +
 geom_hline(yintercept=c(0,0,7),linewidth=.8,linetype="dotdash") +
 geom_line(na.rm=TRUE) + geom_vline(xintercept=c(3,4)) + coord_cartesian(ylim=c(-3,3)) + labs(title="Measurements") + theme_bw()
print(p)
