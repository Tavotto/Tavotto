library(ggplot2)
d <- data.frame(depth=rep(1:2,6), conc=c(2,7,4,8,4,3,1,3,7,6,-2,5),
     root=rep(c("moss","fern","leaf"),each=4), visit=rep(c("2024","2025"),6))
p <- ggplot(d,aes(depth, conc, colour=root,shape=visit)) + geom_point(size=2.7)+
      guides(colour=guide_legend(position="bottom",reverse=TRUE),
             shape=guide_legend(position="right"))
pdf.options(width = 6.5, height = 4.1)
print(p)
