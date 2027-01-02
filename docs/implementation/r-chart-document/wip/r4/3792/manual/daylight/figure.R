library(ggplot2)
d <- data.frame(day=as.Date("2025-06-18")+c(0,2,5,9,12,28,30), value=c(-4,3,1,8,NA,-9,2))
p <- ggplot(d,aes(day,value)) + geom_point(size=3.1,na.rm=TRUE,colour="#345D7C")+
   scale_x_date(date_breaks="1 week",date_labels="%b %d",
       sec.axis=dup_axis(name="Week no.",labels=function(t) format(t,"%V")))+
   labs(y="Δ (W)", title="Sensor output",x="Date")+
   theme_classic() + theme(axis.ticks.length.x.top=unit(-.18,"cm"))
pdf.options(width = 5.9, height = 3.4)
print(p)
