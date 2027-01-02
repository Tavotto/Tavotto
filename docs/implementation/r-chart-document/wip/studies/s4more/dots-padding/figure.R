library(ggplot2)
z <- data.frame(s=rep(c("A", "C", "D"),each=4),t=rep(c("T1","T2"),6),g=rep(c("x_1", "100%", "A$", "B3"),3),v=c(3,2,4,1,5,3,-2,NA,3,1,7,6))
p <- ggplot(z,aes(s,v,fill=g)) + geom_col(position="dodge",na.rm=TRUE) + theme_bw() + labs(title="By phase",fill="Withheld") + theme(legend.position="left",legend.title=element_blank(),legend.text=element_text(size=11,margin=margin(l=7,r=4)))
print(p)
