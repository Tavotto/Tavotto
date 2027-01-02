suppressPackageStartupMessages(library(ggplot2))
set.seed(355)
d <- data.frame(site=rep(c("C","D"),c(7,8)), value=c(0,1,2,2,2,2,7,0,1,2,2,2,NA,3,4))
p <- ggplot(d,aes(site,value)) +
    geom_boxplot(fill="#ABC0CB",colour="#275669",outlier.shape=NA,na.rm=TRUE) +
    geom_jitter(width=.14,height=0,colour="#AE3446",na.rm=TRUE) + theme_classic()
print(p)
