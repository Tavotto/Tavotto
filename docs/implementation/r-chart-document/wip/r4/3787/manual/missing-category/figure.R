library(ggplot2)
d <- data.frame(a=c(1:3,2:4,3:6),b=c(4,-1,6,2,6,8,-2,0,3,8),
     state=rep(c("Ohio","Maine",NA), c(3,3,4)))
p <- ggplot(d,aes(a,b,colour=state))+geom_point(size=2)+
     scale_colour_discrete(na.value="#8B5D31",breaks=c(NA,"Maine"))+
     theme(legend.position="left", legend.justification.left="top")
pdf.options(width = 4.5, height = 3.7)
print(p)
