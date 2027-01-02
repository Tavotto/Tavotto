suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(k=rep(c("cold","hot"),each=12),a=rep(c("A","B"),12),
  v=c(-1,-1,-1,-1,0,0,1,1,1,1,5,5,2,2,2,2,3,3,3,3,3,3,4,4))
p <- ggplot(d,aes(v,k,group=a)) +
    geom_point(aes(colour=a),position=position_jitterdodge(jitter.width=.25,
          jitter.height=0,dodge.width=.64,reverse=TRUE,seed=115L),size=3) +
    theme_bw() + labs(x="Change",y="Air")
ggsave("wide.svg", p, width=6, height=3.75, units="in")
