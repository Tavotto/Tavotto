suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=c(1,2,4,6,7), y=c(2,4,3,5,1))
p <- ggplot(d,aes(x,y)) + geom_point(colour="#9B6632") +
annotate("text", x=c(2,5),y=c(1.5,4),label=c("One","One"),
         colour="#186926",fontface=c("italic","bold")) + coord_flip()
print(p)
