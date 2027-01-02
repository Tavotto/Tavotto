library(ggplot2)
d <- data.frame(s=rep(c("a","b","c"),3),m=1:9,
  region=rep(c("R1","R2","R3"),each=3))
p <- ggplot(d,aes(s,m,fill=region))+geom_col(position="dodge")+
  scale_fill_discrete(breaks=c("R3","R1"),labels=c("third","first"))+
  theme(legend.title.position="top",legend.title=element_text(hjust=1),
      legend.key.spacing.y=unit(2,"mm"))
pdf.options(width = 5.3, height = 4.2)
print(p)
