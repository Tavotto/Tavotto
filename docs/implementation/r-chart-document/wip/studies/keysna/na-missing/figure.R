library(ggplot2)
df <- data.frame(zone=rep(c("Q1","Q2","Q3"),each=3),n=c(2.2,3.1,2,2.4,3,3.2,4,4.7,5),
 g=factor(rep(c("A","B","C"),3),levels=c("A","B","C")))
df$g[2] <- NA
p <- ggplot(df,aes(zone,n,fill=g)) + geom_col(colour="grey20",width=.62,position="dodge") +
 labs(title="Weekly results") + theme_bw() + scale_fill_manual(values=c(A=NA,B="#823462",C="#398577"),na.value=NA)
print(p)
