library(ggplot2)
d <- data.frame(v=c(1.2,1.6,2.2,2.4,2.7,2.9,3.1,3.6,4.1,4.9,5.2,5.4,
        1.1,1.8,2.7,3.1,3.3,3.4,3.9,4.1,4.2,4.3,5.4,5.5),sp=rep(c("Bay","Sound"),each=12))
fig <- ggplot(d,aes(v,fill=sp)) + geom_histogram(boundary=1,position="stack",binwidth=1.5,colour="white",linewidth=.3) + scale_fill_manual(values=c("#1E63A3","#91C5BE"),name="Site") +
    labs(title="Size distribution", x="Mass (g)", y="Count") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
