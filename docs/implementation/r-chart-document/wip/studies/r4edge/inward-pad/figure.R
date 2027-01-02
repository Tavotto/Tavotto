library(ggplot2)
frame <- data.frame(x=c(1,2,3,4,6,8,10),v=c(.11,.23,1.2,NA_real_,1.4,2.5,10))
p <- ggplot(frame,aes(x,v))+geom_point(na.rm=TRUE,size=2.7,colour="#335C89")+
 labs(title="Temperature",x="Time",y="Amount") + theme_bw() + theme(axis.ticks.length=unit(-5,"pt"),axis.text.x=element_text(angle=-14.5,hjust=.15,vjust=.72,margin=margin(t=11)))
print(p)
