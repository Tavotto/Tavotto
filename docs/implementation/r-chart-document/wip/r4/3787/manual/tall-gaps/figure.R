library(ggplot2)
d <- data.frame(site=sprintf("site-%02d",1:15),offset=seq(-1.5,2,length.out=15),v=cos(1:15))
p <- ggplot(d,aes(offset,v,colour=site))+geom_point()+
  theme(legend.text=element_text(size=10), legend.key.height=unit(.6,"cm"),
        legend.key.spacing.y=unit(.23,"mm"),legend.justification="center")
pdf.options(width = 5.3, height = 6.3)
print(p)
