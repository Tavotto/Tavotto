library(ggplot2)
z <- data.frame(s=rep(c("A", "C", "D"),each=4),t=rep(c("T1","T2"),6),g=rep(c("x_1", "100%", "A$", "B3"),3),v=c(3,2,4,1,5,3,-2,NA,3,1,7,6))
p <- ggplot(z,aes(s,v,fill=g)) + geom_col(position="dodge",na.rm=TRUE) + theme_bw() + labs(title="By phase",fill="Withheld") + guides(fill=guide_legend(nrow=2,theme=theme(legend.byrow=TRUE))) + theme(legend.key.height=unit(.85,"cm"),legend.key.width=unit(.8,"cm"),legend.position="bottom")
print(p)
