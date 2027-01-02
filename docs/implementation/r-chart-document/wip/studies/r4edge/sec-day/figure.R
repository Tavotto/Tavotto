library(ggplot2)
frame <- data.frame(x=c(1,2,3,4,6,8,10),v=c(.11,.23,1.2,NA_real_,1.4,2.5,10))
frame$x <- as.Date("2025-01-01") + frame$x
p <- ggplot(frame,aes(x,v))+geom_point(na.rm=TRUE,size=2.7,colour="#335C89")+
 labs(title="Temperature",x="Time",y="Amount") + theme_bw() + scale_x_date(date_breaks="3 days",date_labels="%d",sec.axis=dup_axis(name="Day",labels=function(x) format(x,"%b %d")))
print(p)
