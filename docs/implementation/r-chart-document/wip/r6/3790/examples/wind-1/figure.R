suppressPackageStartupMessages(library(ggplot2))
set.seed(67109)
d <- data.frame(time=rep(1:5,3), v=c(1,1,2,3,4,1,2,2,3,4,-3,1,2,3,NA))
p <- ggplot(d,aes(time,v)) +
    geom_jitter(width=.32,height=.2,colour="#286C67",alpha=.7,size=3.4,na.rm=TRUE) +
    theme_bw()+labs(x="Time",y="Rate")
print(p)
