suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(value=c(1,2,2,3,3.4,4.6,5,6,2.5,3.1,3.7,4.4,4.4,4.8,5,6.5),
                set=rep(c("a","b"),each=8))
p <- ggplot(d,aes(value,group=set)) +
    geom_density(aes(fill=set), colour="#334658", alpha=.5, n=173, show.legend=FALSE) +
    labs(x="Amplitude",y="Density") +theme_minimal()
print(p)
