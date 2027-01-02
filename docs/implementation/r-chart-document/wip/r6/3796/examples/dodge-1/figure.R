suppressPackageStartupMessages(library(ggplot2))
set.seed(421)
d <- data.frame(k=rep(c("A","B"),each=14), a=rep(c("D","T"),14),
  v=c(-3,-3,1,1,0,0,1,1,2,2,NA,4,4,9,1,1,2,2,2,2,3,3,3,3,4,4,6,NA))
p <- ggplot(d,aes(k,v,group=interaction(k,a))) +
    geom_boxplot(na.rm=TRUE,position=position_dodge(.7),width=.59,fill="#CDF1E1",colour="#4C8078") +
    geom_point(aes(colour=a,group=a),position=position_jitterdodge(jitter.width=.23,
         jitter.height=.15,dodge.width=.7,seed=NULL),size=3,na.rm=TRUE) + theme_bw()
print(p)
