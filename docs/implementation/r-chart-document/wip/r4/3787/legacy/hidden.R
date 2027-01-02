library(ggplot2)
d <- data.frame(t=rep(c("a","b"),2),v=c(1,4,2,6),g=rep(c("A","B"),each=2))
p <- ggplot(d,aes(t,v,colour=g))+geom_point()+scale_colour_discrete(guide="none")
print(p)
