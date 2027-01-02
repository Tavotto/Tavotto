library(ggplot2)
frame <- data.frame(x=c(1,2,3,4,6,8,10),v=c(.11,.23,1.2,NA_real_,1.4,2.5,10))
p <- ggplot(frame,aes(x,v))+geom_point(na.rm=TRUE,size=2.7,colour="#335C89")+
 labs(title="Temperature",x="Time",y="Amount") + theme_bw() + scale_x_continuous(position="top") + theme(axis.ticks.length.x.top=unit(-4.5,"pt"),axis.text.x.top=element_text(angle=-27.5,hjust=.22,vjust=.57))
print(p)
