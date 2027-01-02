library(ggplot2)
d <- data.frame(site=rep(c("NW","East","SW","South"), 3),
                 rate=c(2.7,-1.8,4,3, 1.8,NA,3.7,5, 0.2,5.3,-.4,3.5),
                 group=rep(c("red_1", "green $", "blue%"),each=4))
p <- ggplot(d,aes(site, rate, fill=group))+geom_col(position="dodge", na.rm=TRUE) + scale_fill_discrete(labels=c("A\n(pilot)","B","C"))+
    guides(fill=guide_legend(reverse=TRUE)) + theme(legend.position="left",
    legend.title.position="bottom", legend.key.spacing.y=unit(2.3,"mm"))
pdf.options(width = 5.5, height = 3.8)
print(p)
