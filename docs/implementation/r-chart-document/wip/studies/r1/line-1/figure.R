library(ggplot2)
s <- data.frame(hour=0:12, air=c(4,3,1,2,5,NA,8,10,11,9,6,4,3))
fig <- ggplot(s, aes(hour, air)) + geom_line(colour="#1E63A3", linewidth=.85) +
    labs(title="Air temperature after dusk", x="Elapsed time (hours)", y="Temperature (°C)") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
