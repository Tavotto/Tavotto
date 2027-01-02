suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=c(1,2,4,6,7), y=c(2,4,3,5,1))
p <- ggplot(d,aes(x,y)) + geom_point(colour="#9B6632") +
annotate("text",x=c(2,NA,3,4),y=2,label=c("", "No", "Real", "B"),
         fontface=c(3,2,3,4),na.rm=TRUE)
print(p)
