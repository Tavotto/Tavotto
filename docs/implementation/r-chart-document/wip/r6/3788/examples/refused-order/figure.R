suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=0:4,y=c(5,8,5,2,3))
p <- ggplot(d,aes(x,y)) + annotate("text", x=1,y=8,label="High") + geom_line()
print(p)
