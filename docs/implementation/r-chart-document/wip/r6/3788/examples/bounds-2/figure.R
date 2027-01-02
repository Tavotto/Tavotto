suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(t=rep(1:8,2),z=c(-1,1,0,1,NA,3,2,1,5,4,4,6,NA,4,5,4),
                arm=rep(c('A_$%', 'B_"%'),each=8))
p <- ggplot(d, aes(t, group=arm)) +
    geom_ribbon(aes(ymin=z-.65,ymax=z+.8),colour="#426282",fill="#C09335",alpha=.45) +
    coord_flip()+labs(x="Stage", y="Displacement") + theme_bw()
print(p)
