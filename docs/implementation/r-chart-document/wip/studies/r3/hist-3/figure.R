library(ggplot2)
d <- data.frame(v=c(0,.2,.6,1.3,2.1,2.3,2.7,2.9,3.3,4.4,4.7,5.6,5.7,5.9,6.2,6.4,6.7,6.9))
fig <- ggplot(d,aes(v)) + geom_histogram(binwidth=1,boundary=0,fill="#087E77") +
    labs(title="Rainfall intensity", x="Rain (mm/h)", y="Count") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
