suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=seq(1,8),v=c(1,3,1,0,-1,2,3,2))
p <- ggplot(d,aes(x,v)) +
    geom_point(colour="#586A2A",size=3.5) +
    geom_abline(intercept=2.5,slope=-.3,colour="#244560") +
    annotate("text",x=6.3,y=.15,label="Slope",fontface="bold.italic") +
    theme_light()
print(p)
