library(ggplot2)
q <- data.frame(t=c(16,14,12,12.6,11,11.5,9.8,8.1),d=c(0,5,13,20,25,31,40,50))
fig <- ggplot(q,aes(t,d)) + geom_path(colour="#087E77", linewidth=.75) + scale_y_reverse() +
    labs(title="Thermocline profile", x="Temperature (°C)", y="Depth (m)") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
