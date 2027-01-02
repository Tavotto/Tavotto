suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=c(1,2,4,6,7), y=c(2,4,3,5,1))
p <- ggplot(d,aes(x,y)) +
geom_col(fill="#23847A") + geom_text(aes(label=x),fontface="bold",show.legend=FALSE) +
annotate("text",x=4,y=2,label="1",fontface="bold")
print(p)
