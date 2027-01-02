suppressPackageStartupMessages(library(ggplot2))
set.seed(701531L)
grp <- c("A$1","B_2","C%")
d <- data.frame(side=rep(c("slow","fast"), each=18),
  arm=factor(rep(grp,12),levels=grp),
  v=c(-2,-2,-2, -.2,.5,-.25, 1.5,1,1, 2,1.1,2, 3.5,1.6,3, 4,4,NA,
      -3,-3,-3, -.5,-.2,-.7, .2,0,.5, .3,1.5,2, 1,3,2.1, 5,4,4))
fills <- c("#7963AD","#4BA479","#CE5A2C")
pens <- c("#392343","#206249","#7F3222")
p1 <- ggplot(d,aes(v,fill=arm)) +
  geom_histogram(aes(y=after_stat(density)), bins=7,na.rm=TRUE,
    position="identity",alpha=.42) +
  geom_density(inherit.aes=FALSE,mapping=aes(x=v,colour=arm),n=64,na.rm=TRUE,
    alpha=.63,linewidth=.65) +
  scale_fill_manual(values=fills,guide=guide_legend(reverse=TRUE)) +
  scale_colour_manual(values=pens,guide=guide_legend(reverse=TRUE)) +
  scale_x_continuous(sec.axis=dup_axis(name="Distance")) +
  theme_bw() + theme(legend.position="bottom",axis.ticks.length.x.top=grid::unit(-3,"pt")) +
  labs(y="Density",x="Difference")
p2 <- ggplot(d,aes(side,v,fill=arm)) +
  geom_boxplot(width=.72,alpha=.55,staplewidth=.4,na.rm=TRUE,colour="#19506C") +
  geom_point(aes(colour=arm),position=position_jitterdodge(
     seed=109,jitter.width=.32,dodge.width=.7),size=1.8,na.rm=TRUE) +
  scale_y_continuous(sec.axis=sec_axis(~.x*2,name="Twice")) +
  theme_bw() + theme(legend.position="top",axis.ticks.length.y.right=grid::unit(-3,"pt"),
     axis.text.x=element_text(angle=24,hjust=.90))
p3 <- ggplot(d,aes(side,v,fill=arm)) +
  geom_violin(alpha=.44,quantile.linetype="dashed",na.rm=TRUE) +
  scale_y_reverse(sec.axis=dup_axis(name="Reading")) +
  coord_flip() + theme_bw() + theme(legend.position="right",
    axis.ticks.length.x.top=grid::unit(-2,"pt"))
ragg::agg_png("one.png", width=600, height=480, res=120)
print(p1)
invisible(dev.off())
Cairo::Cairo(width=756,height=432,file="two.png",type="png",dpi=108)
print(p2)
invisible(dev.off())
Cairo::CairoPDF("three.pdf",width=6,height=4)
print(p3)
invisible(dev.off())
later <- data.frame(seq=1:13,v=rnorm(13))
final <- ggplot(later,aes(seq,v)) + geom_point(colour="#235487") + ggtitle("Next") + theme_bw()
ggsave("after.svg",plot=final,width=4,height=3)
