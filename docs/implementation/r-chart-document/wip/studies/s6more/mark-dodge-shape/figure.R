library(ggplot2)
set.seed(583)
d <- expand.grid(j=1:9,g=c("April","May","June"),h=c("East","West"))
d$v <- c(-1.2,.2,.4,.4,.4,.45,.6,.8,3.7)[d$j]+ifelse(d$h=="East",.05,0)
d <- d[!(d$g=="May" & d$h=="East"),]
d$g <- factor(d$g,c("April","May","June"))
d$v[c(1,6,27)] <- NA_real_
d <- d[order(d$j,d$g,d$h),]
fig <- ggplot(d,aes(g,v,fill=h)) + geom_boxplot(na.rm=TRUE,position=position_dodge(.83),outlier.shape=NA) +
 geom_point(position=position_jitterdodge(jitter.width=.21,jitter.height=.08,dodge.width=.83,seed=851),
  shape=21,stroke=.86,colour="#894431",alpha=.71,na.rm=TRUE) + labs(title="Repeated samples",x="Month",y="Rate") + theme_bw()
print(fig)
