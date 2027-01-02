library(ggplot2)
d <- data.frame(day=rep(1:4,4),v=c(0,1,1.23,NA,0,2,-2,0,0,2.04,2,0,0,1,1,-1), key=rep(c("a_0","price $","1%","q\""),each=4))
p <- ggplot(d, aes(day,v,colour=key)) + geom_line(na.rm=TRUE) +
    geom_point(size=2.25,na.rm=TRUE) + labs(title="Net loss") + theme_bw()
pdf.options(width=6.8,height=4.32)
print(p)
