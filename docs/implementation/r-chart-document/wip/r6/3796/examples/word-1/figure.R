suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(a=1:6,b=c(-2,2,1,2,.5,-1))
p <- ggplot(d,aes(a,b)) + geom_line(colour="#2C5448") +
    geom_hline(yintercept=.45,colour="#7D416A",linetype="dashed") +
    annotate("text",x=1.8,y=.24,label="Origin",fontface="italic") +
    theme_bw()
print(p)
