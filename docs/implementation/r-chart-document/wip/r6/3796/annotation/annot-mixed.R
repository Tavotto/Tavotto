suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=c(1,2,4,6,7), y=c(2,4,3,5,1))
p <- ggplot(d,aes(x,y)) + geom_point(colour="#9B6632") +
labs(title="Road") + theme(plot.title=element_text(face="bold")) +
annotate("text", x=c(2,3,5),y=c(1.5,3,4),label=c("Mika","Road","Bass"),
         angle=c(-12,25,0),hjust=c(.17,.5,1),colour="#186926",
         fontface=c("bold","italic","bold.italic"))
print(p)
