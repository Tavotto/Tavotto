library(ggplot2)
d <- data.frame(week=1:7, sec=c(145,101,125,128,NA,138,148))
p <- ggplot(d, aes(week,sec)) + geom_line(na.rm=TRUE, linewidth=.61) +
    labs(title="Relay") + theme_classic()
pdf.options(width=5.3,height=3.8)
print(p)
