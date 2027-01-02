library(ggplot2)
d <- data.frame(site=rep(c("N","S"), each=12), v=c(-5,-.3,-.2,0,.2,.2,.3,.4,.5,.5,.6,2,-3,-.1,.3,.3,.4,.4,.4,.5,.7,.9,1.2,NA))

p <- ggplot(d,aes(site,v,fill=site)) +
   geom_boxplot(outlier.shape=17,na.rm=TRUE) +
   annotate("segment",x=c(1,1,2),xend=c(1,2,2),y=c(2.4,2.65,2.65),
            yend=c(2.65,2.65,2.4),colour="#404175",linewidth=.6)+
   annotate("text",x=1.5,y=2.95,label="p < .01",colour="#404175",size=4)+
   theme_bw() + coord_flip()
print(p)
