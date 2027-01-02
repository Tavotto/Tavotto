library(ggplot2)
d <- data.frame(id=c(1,3,7,11,1,3,7,11,1,3,7),
 y=c(1,4,-1,2,1.8,5,3.1,NA_real_,-.9,4.05,2.5),
 g=factor(c(rep("dry",4),rep("wet",4),rep("ref",3)),levels=c("dry","wet","ref")))
d$tag <- rep(c("early","late"),length.out=nrow(d))
p <- ggplot(d,aes(id,y,colour=g)) + geom_point(aes(shape=tag),size=3,na.rm=TRUE) + theme_bw() + labs(shape="Phase",colour="Site",title="Phase checks") + guides(colour=guide_legend(order=2),shape=guide_legend(order=1))
print(p)
