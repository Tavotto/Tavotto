library(ggplot2)
d <- data.frame(week=rep(1:5,3), count=c(2,4,NA,2,4,2,3,1,2,1,3,0,1,-2,1),
 group=rep(c("K\"$","V_%","Z$10"),each=5))
p <- ggplot(d,aes(week,count,colour=group)) + geom_line(na.rm=TRUE)+geom_point(na.rm=TRUE)+
     guides(colour=guide_legend(reverse=TRUE)) + theme(legend.position="top")
pdf.options(width = 6, height = 4.5)
print(p)
