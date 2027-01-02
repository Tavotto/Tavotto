suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(t=rep(1:7,2),v=c(-1,1,3,4,3,5,6,-1,1,2,1,-2,-3,-2),g=rep(c("up","down"),each=7))
p <- ggplot(d,aes(t,v,group=g,colour=g)) +
    geom_point(size=2.4) +
    geom_smooth(aes(fill=g),method="lm",formula=y~x,alpha=.37) +
    theme_bw()+labs(x="Index",y="Net")
print(p)
