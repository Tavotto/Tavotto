suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(k=rep(c("left","right"),each=8), y=c(-4,-2,1,1,2,3,4,8,0,1,2,3,3,5,7,8))
p <- ggplot(d,aes(k,y))+geom_violin(quantile.linetype="solid",quantiles=.5)+theme_classic()
print(p)
