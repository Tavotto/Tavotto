suppressPackageStartupMessages(library(ggplot2))
src <- commandArgs(trailingOnly=TRUE)[1L]
f <- Filter(function(statement) is.call(statement) && identical(statement[[1]], as.name("<-")) &&
  identical(statement[[2]],as.name("trace_ink")),parse(file=file.path(src,"r_lines.R")))
stopifnot(length(f)==1L)
eval(f[[1]])
need <- function(ok,...) stopifnot(ok)
choices <- c(NA,0,.001,.003,.004,.005,.006,.01,.015,.02,.29,.32,.3215,.325,.38,.413,.42,.5,.55,.994,.995,.997,.999,1)
choices <- c(choices, 0:255/255,signif(0:255/255,2))
examples <- expand.grid(a=choices, col=c("#8DBC94","#8DBC9455","#8DBC9400",NA),stringsAsFactors=FALSE)
n <- nrow(examples)
d <- data.frame(x=rep(c(1,3),n),i=rep(seq_len(n),each=2),a=rep(examples$a,each=2),col=rep(examples$col,each=2))
p <- ggplot(d,aes(x=x,ymin=i,ymax=i+.8,group=i,fill=col,alpha=a)) +
 geom_ribbon(colour="#154352") + scale_fill_identity() + scale_alpha_identity() + theme_void()
dev <- svglite::svgstring(4,6)
built <- ggplot_build(p)
grid::grid.draw(ggplot_gtable(built))
invisible(dev.off())
lines <- strsplit(tail(dev(),1L),"\n",fixed=TRUE)[[1L]]
polys <- grep("<polygon",lines,value=TRUE)
b <- built$data[[1]][seq(1,nrow(d),2),]
stopifnot(identical(b$group, seq_len(n)),length(polys)==n,nrow(b)==n)
readstyle <- function(rows,field,default) {
 pattern <- paste0('.*',field,': *([^;]+).*')
 ifelse(grepl(pattern,rows),sub(pattern,'\\1',rows),default)
}
a <- trace_ink(b$fill,b$alpha)
noink <- is.na(b$fill)
a$alpha[noink] <- trace_ink(rep('white',sum(noink)),b$alpha[noink])$alpha
dec <- readstyle(polys,'fill-opacity','1')
rgb <- readstyle(polys,'fill','none')
v <- a$alpha
given <- b$alpha

scalar <- mapply(function(c,a) trace_ink(if (is.na(c)) "white" else c,a)$alpha, b$fill,b$alpha)
check <- scalar==v
take <- check & is.finite(given) & given>0 & given<1 & v>0 & v<1 & given==signif(v,2)
chosen <- ifelse(take,given,v)
facts <- data.frame(input=given,col=b$fill,rgb=rgb,old=v,actual=dec,candidate=chosen,used=take)
write.csv(facts,file='alpha3.csv',row.names=FALSE)
writeLines(lines,'source3.svg')
print(head(facts,24),digits=7)
cat('rows',nrow(facts),'kept',sum(take),'converted',sum(!take),'old vs candidate different',sum(v!=chosen),'\n')
cat('mismatch render opacity',sum(as.numeric(dec)!=signif(v,2)&rgb!='none'),'\n')
cat('mismatch removed opacity',sum(v==0&rgb!='none'),'\n')
cat('mismatch style',sum(signif(v,2)!=signif(chosen,2)),'\n')
cat('mismatch colour',sum(!is.na(b$fill) & v>0 & rgb!=substr(b$fill,1,7)),'\n')
print(head(facts[as.numeric(dec)!=signif(v,2) & rgb!='none',],20),digits=7)

cat("scalar across numeric",sum(scalar!=v), "scalar mismatch actual",sum(as.numeric(dec)!=signif(scalar,2)&rgb!='none'),"kept mismatch", sum(as.numeric(dec)!=chosen & rgb!='none' & take),"\n")
print(unique(facts$input[take & !is.na(b$fill)]),digits=7)
stopifnot(!any(as.numeric(dec)!=signif(scalar,2)&rgb!='none'), !any(scalar==0&rgb!='none'), !any(signif(v,2)!=signif(chosen,2)),
           !any(!is.na(b$fill) & scalar>0 & rgb!=substr(b$fill,1,7)), !any(is.na(b$fill)&rgb!='none'),
           !any(as.numeric(dec)!=chosen & rgb!='none' & take))
