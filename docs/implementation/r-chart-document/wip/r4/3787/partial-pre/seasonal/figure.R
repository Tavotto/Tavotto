library(ggplot2)
d <- data.frame(season=rep(c("May","June","July"),2), n=c(2,3,6,-3,NA,5), bin=rep(c("A","B"),each=3))
p <- ggplot(d, aes(season,n,fill=bin)) + geom_col(na.rm=TRUE,position="dodge") +
    labs(fill="Groups",title="Runoff",y="mm") + theme(legend.position="top")
pdf.options(width=6.4,height=3.85)
print(p)
