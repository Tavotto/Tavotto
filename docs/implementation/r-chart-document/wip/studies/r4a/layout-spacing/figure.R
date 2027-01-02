library(ggplot2)
d <- data.frame(zone=rep(c("East","West","North"),each=3),
 g=factor(rep(c("成本$","n_2","k%\"A"),3),levels=c("成本$","n_2","k%\"A")),
 value=c(4.1,5,4.4,-2.2,1.2,0.5,7,6,NA_real_))
p <- ggplot(d,aes(zone,value,fill=g)) + geom_col(position="dodge",width=.62,na.rm=TRUE) +
 labs(title="Daily balance",x="Zone",y="Value",fill="Type") + theme_bw() + theme(legend.key.width=grid::unit(11,"mm"),legend.key.spacing.y=grid::unit(6,"pt"),legend.text=element_text(hjust=1))
print(p)
