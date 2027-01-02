library(ggplot2)
set.seed(123)
d <- data.frame(g=rep(c("A","B"),each=14), h=rep(c("HD","LD"),14),
    v=c(-1,-.1,.1,.2,.3,.4,.4,.4,.6,.7,.8,.9,.9,5,-2,-1,-1,-.4,0,.1,.2,.2,.3,.5,.8,.8,.9,NA))
d$g <- factor(d$g, labels=c("甲组","乙组"))
p <- ggplot(d,aes(g,v,fill=g)) + geom_boxplot() + theme(text=element_text(family="Noto Sans CJK SC"))
print(p)
