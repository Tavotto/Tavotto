library(ggplot2)
z <- data.frame(x=c("March","April","July","December"),v=c(-2.1,3,5,4))
p <- ggplot(z,aes(x,v)) + geom_col(fill="#2E8077",width=.58) +
 labs(title="Reporting window",x="Month",y="Near zero") + theme_bw() + theme_classic() + theme(axis.text.x=element_text(angle=-41,hjust=.25,vjust=.85),axis.line.y=element_line(linewidth=.74,colour="#682E58"))
print(p)
