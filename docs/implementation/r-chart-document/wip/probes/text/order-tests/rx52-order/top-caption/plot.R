library(ggplot2)
z <- data.frame(k=c("A","B","C","D"),n=c(2,3,4,5),g=c("n","s","s","n"),note=c("AA","AA",NA,"D"))
p <- ggplot(z,aes(k,n)) + geom_col(aes(fill=g),width=.72) +
     geom_text(aes(label=note),vjust=-.3,colour="#253446",na.rm=TRUE) +
     scale_y_continuous(limits=c(0,7)) + theme_bw()
p <- p + labs(title="Header",subtitle="Local",caption="Footer") + theme(legend.position="top")
print(p)
