library(ggplot2)
d <- data.frame(cat=rep(c("A","B","C","D","E"),c(8,5,11,7,10)))
fig <- ggplot(d,aes(cat))+geom_bar(width=.66,fill="#D88D27") +
    labs(title="Visit counts", x="Location", y="Visits") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
