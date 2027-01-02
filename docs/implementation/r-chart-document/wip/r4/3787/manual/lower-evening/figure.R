library(ggplot2)
d <- data.frame(site=rep(c("NW","East","SW","South"), 3),
                 rate=c(2.7,-1.8,4,3, 1.8,NA,3.7,5, 0.2,5.3,-.4,3.5),
                 group=rep(c("red_1", "green $", "blue%"),each=4))
p <- ggplot(d,aes(site, rate, fill=group))+geom_col(position="dodge", na.rm=TRUE) + scale_fill_discrete(breaks=c("red_1","blue%")) +
    theme_bw() + theme(legend.position="bottom",legend.key.size=unit(.9,"cm"))
pdf.options(width = 5.8, height = 4.6)
print(p)
