library(ggplot2)
d <- data.frame(r=c(1,2,5,8,13,21),v=c(-2,0,-.8,3.4,3.5,2.1))
p <- ggplot(d, aes(r,v)) + geom_point(shape=21,size=4,stroke=.7,colour="#614D4D",fill="#98A0B0") +
    theme_bw() + labs(title="Loop")
pdf.options(width=5.65,height=4.11)
print(p)
