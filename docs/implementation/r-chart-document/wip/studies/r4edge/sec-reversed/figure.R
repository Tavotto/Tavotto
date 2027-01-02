library(ggplot2)
frame <- data.frame(x=c(1,2,3,4,6,8,10),v=c(.11,.23,1.2,NA_real_,1.4,2.5,10))
p <- ggplot(frame,aes(x,v))+geom_point(na.rm=TRUE,size=2.7,colour="#335C89")+
 labs(title="Temperature",x="Time",y="Amount") + theme_bw() + scale_y_reverse(sec.axis=sec_axis(~.*2+7,name="Reverse")) + theme(axis.text.y.right=element_text(angle=24.5,hjust=1,vjust=.14))
print(p)
