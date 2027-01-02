library(ggplot2)
d <- data.frame(t=rep(c("pre","post"),4), change=c(-2,-5, 7,3, 2,6, 0,-1), arm=rep(c("WK1","WK2","WK3","WK4"),each=2))
p <- ggplot(d,aes(t,change,fill=arm))+geom_col(position="dodge") +
     guides(fill=guide_legend(nrow=2,byrow=TRUE)) + scale_y_continuous(limits=c(-6,13))+
     theme(legend.position="inside",legend.position.inside=c(.92,.91),
           legend.justification.inside=c(1,1),legend.title.position="left")
pdf.options(width = 5.7, height = 4.5)
print(p)
