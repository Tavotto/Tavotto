library(ggplot2)
frame <- data.frame(x=c(1,2,3,4,6,8,10),v=c(.11,.23,1.2,NA_real_,1.4,2.5,10))
p <- ggplot(frame,aes(x,v))+geom_point(na.rm=TRUE,size=2.7,colour="#335C89")+
 labs(title="Temperature",x="Time",y="Amount") + theme_bw() + scale_y_continuous(sec.axis=dup_axis(name="Y'")) + scale_x_continuous(sec.axis=dup_axis(name="X'")) + theme(axis.ticks.length.y.left=unit(-5,"pt"),axis.ticks.length.y.right=unit(2,"pt"),axis.text.x.top=element_text(angle=-19,hjust=0,vjust=0))
print(p)
