library(ggplot2)
d <- data.frame(arm=c("p","q","r"),v=c(4,-2,3))
p <- ggplot(d,aes(arm,v)) + geom_col() + geom_linerange(aes(ymin=v-.35,ymax=v+.42),linetype="dashed",linewidth=1)
print(p)
