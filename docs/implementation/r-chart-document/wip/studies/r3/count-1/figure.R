library(ggplot2)
d <- data.frame(zone=rep(c("A","B","C","D"),c(9,7,3,5)))
fig <- ggplot(d,aes(zone)) + geom_bar(fill="#087E77",width=.66) + geom_text(stat="count",aes(label=after_stat(count)),vjust=1.4,colour="white") +
    labs(title="Site allocation", x="Zone", y="Samples") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
