library(ggplot2)
d <- data.frame(id=c(1,3,7,11,1,3,7,11,1,3,7),
 y=c(1,4,-1,2,1.8,5,3.1,NA_real_,-.9,4.05,2.5),
 g=factor(c(rep("dry",4),rep("wet",4),rep("ref",3)),levels=c("dry","wet","ref")))
p <- ggplot(d,aes(id,y,colour=g)) + geom_line(linewidth=.54,na.rm=TRUE) + geom_point(aes(shape=g),na.rm=TRUE,size=2.9) + scale_colour_discrete(breaks=c("ref","wet","dry")) + scale_shape_discrete(breaks=c("ref","wet","dry")) + theme_bw() + labs(title="Order")
print(p)
