library(ggplot2)
d <- data.frame(x=1:9, y=c(4,-2,1,5,-6,4,-2,7,9), ink=rep(c("#D74759","#226045","#157896"),3), a=rep(c(1,.6,.4),3), s=c(2,1,4,3,1,2,3,2,1), g=rep(c("Near","Far","East"),each=3), day=as.Date("2024-01-02")+c(1,9,12,54,67,85,101,140,159))
p <- ggplot(d,aes(x,y)) + geom_point(aes(colour=I(ink),size=I(s),alpha=I(a),shape=I(rep(c(15,16,17),3))))
print(p)
