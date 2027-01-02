suppressPackageStartupMessages({library(ggplot2);library(svglite)})
pdf(NULL)
seed <- 'd <- data.frame(x=rep(c("A","C","B"),2),y=c(1,3,7,4,2,5),g=rep(c("first","second"),each=3))'
cases <- c(
 nocap = "ggplot(d[1:3,], aes(x,y)) + geom_col() + geom_errorbar(aes(ymin=y-.5,ymax=y+.4),width=0)",
 zero = "ggplot(d[1:3,], aes(x,y)) + geom_col() + geom_errorbar(aes(ymin=y,ymax=y),width=.4)",
 noobserved = "ggplot(d[1:3,], aes(x,y)) + geom_col() + geom_pointrange(aes(x=x,ymin=y-.8,ymax=y+.7),inherit.aes=FALSE)",
 side = 'ggplot(d[1:3,], aes(y,x)) + geom_col(orientation="y") + geom_linerange(aes(xmin=y-.2,xmax=y+.6),orientation="y")',
 toggle = 'ggplot(d[1:3,], aes(y,x)) + geom_col(orientation="y") + geom_crossbar(aes(xmin=y-.2,xmax=y+.6),orientation="y",width=.3,fill="gold") + coord_flip()',
 dodged = 'ggplot(d, aes(x,y,fill=g)) + geom_col(position="dodge") + geom_point(position=position_dodge(.9))',
 fixed = 'ggplot(d, aes(x,y,fill=g)) + geom_col(position="dodge") + geom_point(position=position_dodge(.9),show.legend=FALSE)',
 split = 'ggplot(d, aes(x,y)) + geom_col(aes(fill=g),position="dodge") + geom_point(aes(group=g),position=position_dodge(.9))',
 error = 'ggplot(d, aes(x,y,fill=g)) + geom_col(position="dodge") + geom_errorbar(aes(ymin=y-.6,ymax=y+.7),position=position_dodge(.9),width=.25)',
 cross = 'ggplot(d, aes(x,y,fill=g)) + geom_col(position="dodge") + geom_crossbar(aes(ymin=y-.6,ymax=y+.7),position=position_dodge(.9),width=.25)',
 hist = 'ggplot(d, aes(y,fill=g)) + geom_histogram(breaks=c(0,2,5,7),position="fill",colour="grey50")',
 transparent = 'ggplot(d, aes(y,fill=g)) + geom_histogram(position="identity",binwidth=1,alpha=.43,colour="grey20",linewidth=.45)',
 weights = 'ggplot(d, aes(y, weight=y,fill=g)) + geom_bar(position="fill") + scale_y_continuous(labels=scales::percent)',
 nonuniform = 'ggplot(d[1:3,], aes(x,y)) + geom_col() + geom_crossbar(aes(ymin=y-.6,ymax=y+.7),width=c(.1,.3,.5))'
)
cases <- c(
 missing = 'ggplot(d[1:3,], aes(x,y)) + geom_col() + geom_pointrange(aes(y=c(1.0,NA_real_,7.0),ymin=y-.8,ymax=y+.7),na.rm=TRUE)',
 direct = 'ggplot(d[1:3,], aes(y,x)) + geom_col(orientation="y") + geom_pointrange(aes(xmin=y-.2,xmax=y+.6),orientation="y",shape=21,fill="white",colour="blue")',
 nanx = 'ggplot(data.frame(x=c(NA,"A","B"), y=c(1,3,4)),aes(x,y)) + geom_col()',
 off = 'ggplot(d[1:3,], aes(x,y)) + geom_col() + geom_pointrange(aes(ymin=y-.8,ymax=y+.7),shape=NA_integer_,na.rm=TRUE)',
 cases[-(1:3)]
)
print(GeomPointrange$required_aes)
for (tag in names(cases)) tryCatch({
 script <- c("library(ggplot2)",seed,paste0("p <- ",cases[[tag]]),"print(p)")
 writeLines(script,paste0(tag,".R"))
 eval(parse(text=script[-4]))
 svglite(paste0(tag,'.svg'), width=5,height=4)
 built <- ggplot_build(p)
 print(p)
 invisible(dev.off())
 cat('\n***',tag,'\n')
 if (length(built$data)>1L) print(built$data[[2L]]) else print(built$data[[1L]])
}, error=function(e) {cat('FAILED',tag,conditionMessage(e),'\n'); if(dev.cur()>2L) invisible(dev.off())})
