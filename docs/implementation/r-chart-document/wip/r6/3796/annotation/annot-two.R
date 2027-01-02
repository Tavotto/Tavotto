suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=c(1,2,4,6,7), y=c(2,4,3,5,1))
p <- ggplot(d,aes(x,y)) + geom_point(colour="#9B6632") +
annotate("text", x=2, y=2,label="Same",fontface=2) +
annotate("text", x=4,y=4,label="Same",fontface=3)
print(p)
