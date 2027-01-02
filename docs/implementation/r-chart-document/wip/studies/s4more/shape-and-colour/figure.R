library(ggplot2)
d <- data.frame(id=c(1,3,7,11,1,3,7,11,1,3,7),
 y=c(1,4,-1,2,1.8,5,3.1,NA_real_,-.9,4.05,2.5),
 g=factor(c(rep("dry",4),rep("wet",4),rep("ref",3)),levels=c("dry","wet","ref")))
d$k <- c(rep(c("g2","group3","g1"),3),"g1","g2")
p <- ggplot(d,aes(id,y,colour=g)) + geom_point(aes(shape=k),na.rm=TRUE,size=2.9) + guides(colour=guide_legend(order=2),shape=guide_legend(order=1)) + theme_bw() + labs(title="Separate")
print(p)
