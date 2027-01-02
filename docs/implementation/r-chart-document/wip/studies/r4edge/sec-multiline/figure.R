library(ggplot2)
frame <- data.frame(x=c(1,2,3,4,6,8,10),v=c(.11,.23,1.2,NA_real_,1.4,2.5,10))
p <- ggplot(frame,aes(x,v))+geom_point(na.rm=TRUE,size=2.7,colour="#335C89")+
 labs(title="Temperature",x="Time",y="Amount") + theme_bw() + scale_y_continuous(sec.axis=sec_axis(~.*10,name="Rate\nunit",breaks=c(10,40,80),labels=c("10\n开始","40\nnext","80\n最后"))) + theme(axis.text.y.right=element_text(angle=15,hjust=.16,vjust=.83,lineheight=.92))
print(p)
