suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(v=c(-2,-2,-1.25,-1,-.45,-.3,0,0,.05,.4,1.5,1.7,3.2,NA))
p <- ggplot(d,aes(v)) + geom_density(n=128,fill="#458F90",colour="#1A5556",alpha=.4,na.rm=TRUE) +
    geom_vline(xintercept=0,colour="#B4682E",linetype="dotted") + theme_classic()
print(p)
