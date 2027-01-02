library(ggplot2)
library(svglite)
d <- data.frame(x=rep(c("A","C","B"),2), y=c(-2,-1,0,-3,5,4), g=rep(c("first","last"),each=3))
hr <- data.frame(x=c(1.2,1.3,1.8,2.4,2.5,2.9,3.1,3.5,3.6,4.1),g=rep(c("first","last"),each=5))
hx <- ggplot(hr,aes(x,fill=g))
cx <- ggplot(d,aes(x,y,fill=g))
nx <- ggplot(transform(d,y=c(1,2,-3,NA,5,6)),aes(x,y,fill=g))
for (k in c("stack","fill","dodge","blank","na","dropna","error","range","histo","histod","histop","histou","histof","histoe","histom","histos","histob","histoh","histoo")) {
 p <- switch(k,stack=cx+geom_col(),fill=cx+geom_col(position="fill"),dodge=cx+geom_col(position="dodge"),
 blank=ggplot(d,aes(x,y))+geom_col(),na=nx+geom_col(),dropna=nx+geom_col(na.rm=TRUE),
 error=cx+geom_col(position="dodge")+geom_errorbar(aes(ymin=y-.1,ymax=y+.1),position=position_dodge(.9),width=.2),
 range=cx+geom_col(position="dodge")+geom_linerange(aes(ymin=y-.1,ymax=y+.1),position=position_dodge(.9)),
 histo=hx+geom_histogram(binwidth=.5),
 histod=hx+geom_histogram(binwidth=.5,position="dodge"),
 histop=hx+geom_histogram(binwidth=.5,position="fill"),
 histou=hx+geom_histogram(breaks=c(1,1.5,2.5,4.6)),
 histof=hx+geom_histogram(binwidth=.5,position="identity",alpha=.6),
 histoe=hx+geom_histogram(binwidth=.5,colour="black"),
 histom=ggplot(hr,aes(x))+geom_histogram(binwidth=.5,colour="black"),
 histos=ggplot(hr,aes(x))+geom_histogram(breaks=c(1,1.5,2.5,4.6)),
 histob=hx+geom_histogram(bins=7),
 histoh=ggplot(hr,aes(y=x,fill=g))+geom_histogram(binwidth=.5,orientation="y"),
 histoo=hx+geom_histogram(binwidth=.5,pad=TRUE))
 b <- ggplot_build(p)
 cat(k, class(p$layers[[1]]$geom)[1],"\n")
 for (z in b$data) {
   print(z[intersect(c("x","y","ymin","ymax","xmin","xmax","flipped_aes","group","fill","count"),names(z))])
 }
 print(b$plot$labels)
 svglite(paste0("bar-",k,".svg"),5,4)
 print(p)
 dev.off()
}
