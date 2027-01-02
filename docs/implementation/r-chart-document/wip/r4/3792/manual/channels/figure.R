library(ggplot2)
d <- data.frame(x=c(0,1,2,3),z=c(1.3,-2,3,4.2))
p <- ggplot(d,aes(x,z))+geom_point(size=3.3,colour="#30578C")+
  scale_x_continuous(breaks=0:3,labels=c("$ 7","40%","A_4","5\"")) +
  theme_minimal()+theme(axis.text.x=element_text(angle=-38,hjust=.12,vjust=.2))+
  labs(title="Difference by channel", x="Channel", y="Difference")
pdf.options(width = 5.5, height = 3.25)
print(p)
