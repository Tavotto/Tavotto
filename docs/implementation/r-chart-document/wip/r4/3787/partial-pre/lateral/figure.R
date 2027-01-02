library(ggplot2)
d <- data.frame(town=rep(c("城南","城北","市区"),2), v=c(2,3,5,3,-2,7), tier=rep(c("A","B"),each=3))
p <- ggplot(d, aes(town,v,fill=tier)) + geom_col(width=.7,position="dodge") +
    coord_flip() + labs(title="每月用量",fill="分组") + theme(legend.position="left")
pdf.options(width=5.8,height=3.5)
print(p)
