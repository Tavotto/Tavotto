suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=c(1,2,4,6,7), y=c(2,4,3,5,1))
p <- ggplot(d,aes(x,y)) + geom_point(colour="#9B6632") +
annotate("text",x=2,y=NA_real_,label="Lost",fontface="bold",na.rm=TRUE) +
annotate("text",x=4,y=2,label="Actual",fontface="italic")
print(p)
