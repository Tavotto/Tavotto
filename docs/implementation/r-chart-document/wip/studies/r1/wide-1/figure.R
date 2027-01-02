library(ggplot2)
s <- data.frame(day=1:14, bikes=c(17,20,24,16,14,30,38,25,22,14,18,20,29,39))
fig <- ggplot(s, aes(day,bikes)) + geom_line(colour="#087E77") + geom_point(size=2.8,colour="#1E3553") +
    labs(title="Bike count", x="Day", y="Bikes") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
