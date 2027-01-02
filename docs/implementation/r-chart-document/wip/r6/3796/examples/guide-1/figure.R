suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(t=c(-3,-2,-2,-1,-.1,0,.2,1,2,2,3,3,4,4,5,6),g=rep(c("A","B"),each=8))
p <- ggplot(d,aes(t,fill=g)) +
    geom_density(n=91,colour="#333A43",alpha=.42) +
    guides(fill=guide_legend(reverse=TRUE)) + theme_bw() +
    theme(legend.position="bottom") + labs(x="Delta",y="Mass",fill="Trial")
print(p)
