library(ggplot2)
set.seed(123)
d <- data.frame(g=rep(c("A","B"),each=14), h=rep(c("HD","LD"),14),
    v=c(-1,-.1,.1,.2,.3,.4,.4,.4,.6,.7,.8,.9,.9,5,-2,-1,-1,-.4,0,.1,.2,.2,.3,.5,.8,.8,.9,NA))
p <- ggplot(d,aes(g,v,fill=h)) + geom_boxplot() + geom_point(aes(colour=h),shape=21,position=position_jitterdodge(seed=923))
print(p)
