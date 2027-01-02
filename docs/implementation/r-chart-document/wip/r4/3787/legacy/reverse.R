library(ggplot2)
d <- data.frame(t=rep(1:2,2),v=c(1,4,2,6),g=rep(c("A","B"),each=2))
p <- ggplot(d,aes(t,v,colour=g))+geom_point()+
    guides(colour=guide_legend(reverse=TRUE))
print(p)
