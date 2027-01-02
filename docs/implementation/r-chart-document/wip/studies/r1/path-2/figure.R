library(ggplot2)
a <- seq(0,2*pi,length.out=29)
q <- data.frame(u=sin(a),v=cos(a)+.4*sin(a))
fig <- ggplot(q,aes(u,v)) + geom_path(colour="#BE493D", linewidth=.8, linejoin="round") +
    labs(title="Phase portrait", x="Current (A)", y="Voltage (V)") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
