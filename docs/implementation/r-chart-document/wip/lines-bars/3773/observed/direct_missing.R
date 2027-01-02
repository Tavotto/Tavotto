library(ggplot2)
d <- data.frame(arm=c("p","q","r"),v=c(4,-2,3))
p <- ggplot(d,aes(v,arm)) + geom_col(orientation='y') + geom_pointrange(aes(x=c(4,NA_real_,3),xmin=v-.25,xmax=v+.5),orientation='y',shape=21,fill='white',colour='navy',na.rm=TRUE)
print(p)
