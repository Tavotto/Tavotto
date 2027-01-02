library(ggplot2)
set.seed(43159)
u <- c(9.2,-1,-.1,.3,.3,.56,.77,.8,.8,.94,1.2,1.6,-4,9.2)
v <- c(-6.1,-.41,.3,.3,.31,.6,.7,.8,1,1.4,2,NA)
d <- data.frame(g=rep(c("A","B"),c(length(u),length(v))),v=c(u,v))
d <- d[order(rep(seq_along(u),2,length.out=nrow(d)),d$g),]
fig <- ggplot(d,aes(g,v)) + geom_boxplot(outlier.shape=17,colour="#492C7E",alpha=.52,outlier.stroke=.12,outlier.size=2.9,na.rm=TRUE) + labs(title="Repeated samples",x="Month",y="Rate") + theme_bw()
print(fig)
