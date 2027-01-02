suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(time=1:9, net=c(1,3,NA,2.5,2.75,-2,-3,1,4))
p <- ggplot(d,aes(time,net)) + geom_area(fill="#38947E",colour="#1B6C61",alpha=.41,na.rm=TRUE) +
    geom_hline(yintercept=0,colour="#64345A",linetype="longdash") + theme_minimal()
print(p)
