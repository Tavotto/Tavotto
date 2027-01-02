library(ggplot2)
d <- data.frame(id=c(1,3,7,11,1,3,7,11,1,3,7),
 y=c(1,4,-1,2,1.8,5,3.1,NA_real_,-.9,4.05,2.5),
 g=factor(c(rep("dry",4),rep("wet",4),rep("ref",3)),levels=c("dry","wet","ref")))
p <- ggplot(d,aes(id,y,colour=g)) + geom_point(size=2.3,na.rm=TRUE) + labs(title="Strata",colour="Zone") + theme_bw() + scale_colour_discrete(labels=c(dry="甲\n乙",wet="Phase 2",ref="g$%")) + guides(colour=guide_legend(reverse=TRUE)) + theme(legend.position="bottom")
print(p)
