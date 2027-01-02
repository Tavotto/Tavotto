library(ggplot2)
frame <- data.frame(x=c(1,2,3,4,6,8,10),v=c(.11,.23,1.2,NA_real_,1.4,2.5,10))
p <- ggplot(frame,aes(x,v))+geom_point(na.rm=TRUE,size=2.7,colour="#335C89")+
 labs(title="Temperature",x="Time",y="Amount") + theme_bw() + scale_y_continuous(sec.axis=dup_axis(name=NULL)) + theme(axis.text.y.right=element_blank(),axis.ticks.y.right=element_blank())
print(p)
