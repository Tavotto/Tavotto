library(ggplot2)
d <- data.frame(hour=rep(c("11 am","4 pm","8 pm","11 pm"),each=2),
   temp=c(6,8,9,8,2,1,-3,-2), batch=rep(c("M","U"),4))
p <- ggplot(d,aes(hour,temp,fill=batch))+geom_col(position="dodge")+
  geom_errorbar(aes(ymin=temp-.85,ymax=temp+.5,colour=batch),linewidth=.8,width=.26,
                position=position_dodge(width=.9))+
  theme(legend.position="bottom",legend.key.width=unit(1,"cm"))
pdf.options(width = 6.2, height = 3.65)
print(p)
