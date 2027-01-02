library(ggplot2)
z <- data.frame(x=c("March","April","July","December"),v=c(-2.1,3,5,4))
p <- ggplot(z,aes(x,v)) + geom_col(fill="#2E8077",width=.58) +
 labs(title="Reporting window",x="Month",y="Near zero") + theme_bw() + scale_x_discrete(position="top") + theme(axis.text.x=element_text(angle=45,hjust=0),axis.ticks.length=unit(-.12,"cm"))
print(p)
