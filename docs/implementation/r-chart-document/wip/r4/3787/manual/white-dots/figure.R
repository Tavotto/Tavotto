library(ggplot2)
d <- data.frame(s=c(1:3,1:4), v=c(2,1,-2, 0,4,1,2), type=rep(c("dry","wet"),c(3,4)))
p <- ggplot(d,aes(s,v,colour=type))+geom_point(size=4.2)+theme_bw()+
    theme(legend.key.size=unit(.45,"cm"),legend.title.position="bottom")
pdf.options(width = 4.2, height = 3.2)
print(p)
