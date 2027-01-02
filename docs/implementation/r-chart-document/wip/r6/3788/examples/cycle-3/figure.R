suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(a=seq(.5,4,.5),b=c(6,6,2,3,-3,1,4,4))
p <- ggplot(d,aes(a,b)) +
    geom_point(colour="#13625B",size=2.3) +
    geom_hline(yintercept=-1.25,colour="#A75A24") +
    geom_vline(xintercept=3.25,linetype="dotdash",colour="#4765B3") +
    geom_abline(intercept=8.75,slope=-3.25,colour="#944066",linetype="twodash") +
    geom_segment(aes(xend=a+.2,yend=b),colour="#13625B",linewidth=.6) +
    annotate("segment", x=.5,xend=4,y=-2,yend=-2,colour="#1D2631") +
    labs(title="重复测量",x="时间",y="净变化") + theme_minimal()
print(p)
