library(ggplot2)
d <- data.frame(v=c(4,5,5,6,6,6,7,7,7,7,8,8,8,9,9,9,9,9,10,10,11,12))
fig <- ggplot(d,aes(v)) + geom_histogram(binwidth=1,boundary=.5,colour="white",fill="#1E63A3",linewidth=.4) +
    labs(title="Larval length", x="Length (mm)", y="Count") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
