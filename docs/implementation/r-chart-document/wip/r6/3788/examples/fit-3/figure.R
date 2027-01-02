suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=1:7,y=c(2,2.01,4,5,3,4,8))
p <- ggplot(d,aes(x,y)) +
    geom_smooth(method="lm",formula=y~poly(x,2),n=23,se=FALSE,colour="#724764") +
    geom_point(colour="#252F4C",size=3) +theme_bw() + labs(title="Model")
print(p)
