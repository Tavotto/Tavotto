library(ggplot2)
d <- data.frame(x=rep(1:3,3), y=c(3,2,1,5,-1,2,2,5,0),g=rep(c("干燥","控水","自然"),each=3))
p <- ggplot(d,aes(x,y,colour=g))+geom_point(size=3.5)+
     labs(title="春耕观测",colour="水分", x="月份",y="高度") +
     theme(legend.position="bottom",legend.title=element_text(hjust=1),
      plot.title=element_text(size=11))
pdf.options(width = 6, height = 4)
print(p)
