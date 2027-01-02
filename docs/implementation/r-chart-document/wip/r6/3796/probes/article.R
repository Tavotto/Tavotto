suppressPackageStartupMessages(library(ggplot2))
g <- function(p) {
 gt <- ggplotGrob(p)
 ch <- gt$grobs[[which(gt$layout$name=="panel")]]$children
 print(length(p$layers))
 print(paste(vapply(ch,function(g) class(g)[1],""),names(ch),sep=":"))
 for (a in ch) if (inherits(a,"text")) print(list(label=a$label,font=a$gp$font))
}
svglite::svgstring(5,4)
d <- data.frame(x=1:4,y=c(1,3,2,4))
base <- ggplot(d,aes(x,y)) + geom_point() + theme_bw()
g(base + annotate("text",x=1.5,y=2.5,label="One",fontface="italic") +
  annotate("text",x=2.7,y=3.6,label="Two",fontface="bold.italic"))
g(base + annotate("text",x=c(1.5,2,2.4,3,3.5),y=c(2,2.5,3,3.5,NA),label=c("a","","b","c","d"),fontface=c("italic","italic","bold","bold.italic","italic")))
g(ggplot(d,aes(x,y))+geom_col()+geom_text(aes(label=x))+annotate("text",x=1.5,y=2.5,label="A",fontface=2)+theme_void())
g(base + annotate("text",x=1,y=NA_real_,label="no",fontface="bold")+annotate("text",x=1,y=3,label="yes",fontface="italic"))
invisible(dev.off())
