library(ggplot2)
d <- data.frame(u=rep(3:5,4), score=c(8,5,2,9,1,3,0,1,5,3,4,3),
  grade=rep(c("Control","New","Local","Other"),each=3))
p <- ggplot(d,aes(u,score,shape=grade))+geom_point(size=2.8)+
   guides(shape=guide_legend(ncol=2,byrow=FALSE))+
   theme(legend.position="bottom", legend.text.position="top",
      legend.title.position="right")
pdf.options(width = 5.7, height = 3.4)
print(p)
