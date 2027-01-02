suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(g=rep(c('A_%$','B_"'),c(9,7)),v=c(-3,0,1,1,2,2,3,5,13,-2,-1,1,3,3,3,11))
p <- ggplot(d,aes(g,v)) +
    geom_boxplot(staplewidth=.55,linewidth=.62,outlier.size=2.7,linetype="solid",
                 fill="#8BC0DF",colour="#465E75") +theme_bw()
print(p)
