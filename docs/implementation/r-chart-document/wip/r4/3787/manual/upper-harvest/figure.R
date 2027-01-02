library(ggplot2)
d <- data.frame(site=rep(c("NW","East","SW","South"), 3),
                 rate=c(2.7,-1.8,4,3, 1.8,NA,3.7,5, 0.2,5.3,-.4,3.5),
                 group=rep(c("red_1", "green $", "blue%"),each=4))
p <- ggplot(d,aes(site, rate, fill=group))+geom_col(position="dodge", na.rm=TRUE) +
  labs(fill="Site",title="Seasonal growth") + theme(legend.position="top",
    legend.title.position="left",legend.text=element_text(hjust=.5),
    legend.key.width=unit(.72,"cm"),legend.key.height=unit(.55,"cm"),
    legend.key.spacing.x=unit(.12,"in"))
pdf.options(width = 6.25, height = 3.8)
print(p)
