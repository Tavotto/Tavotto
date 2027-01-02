library(ggplot2)
d <- data.frame(t=1:6,m=c(5.1,5.4,5.8,4.2,4.9,6.4))
fig <- ggplot(d,aes(t,m)) + geom_point(shape=21,size=3.4,stroke=1,colour="#1E3553",fill="#D88D27",alpha=.65) +
    labs(title="Trace metals", x="Batch", y="Copper (µg)") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
