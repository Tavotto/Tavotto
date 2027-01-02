suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(t=c(1,2,3,4,5,1,2,3,5),m=c(1.1,1,2.1,2,1.8,1.1,3,4.1,2),
                g=rep(c("dry","wet"), c(5,4)))
p <- ggplot(d, aes(t, m, group=g)) +
    geom_area(aes(fill=g), alpha=.60, show.legend=FALSE) +
    labs(y="Mass",x="Day") + theme_classic()
print(p)
