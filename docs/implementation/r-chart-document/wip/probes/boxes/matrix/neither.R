suppressPackageStartupMessages(library(ggplot2))
set.seed(701531L)
grp <- c("A$1","B_2","C%")
d <- data.frame(side=rep(c("slow","fast"), each=18),
  arm=factor(rep(grp,12),levels=grp),
  v=c(-2,-2,-2, -.2,.5,-.25, 1.5,1,1, 2,1.1,2, 3.5,1.6,3, 4,4,NA,
      -3,-3,-3, -.5,-.2,-.7, .2,0,.5, .3,1.5,2, 1,3,2.1, 5,4,4))
fills <- c("#7963AD","#4BA479","#CE5A2C")
pens <- c("#392343","#206249","#7F3222")
p2 <- ggplot(d,aes(side,v,fill=arm)) +
  geom_boxplot(width=.72,alpha=.55,staplewidth=.4,na.rm=TRUE,colour="#19506C") +
  geom_point(aes(colour=arm),position=position_jitterdodge(
     seed=109,jitter.width=.32,dodge.width=.7),size=1.8,na.rm=TRUE) +
  scale_y_continuous(sec.axis=sec_axis(~.x*2,name="Twice")) +
  theme_bw() + theme(legend.position="top",axis.ticks.length.y.right=grid::unit(-3,"pt"),
     axis.text.x=element_text(angle=24,hjust=.90))
print(p2)
