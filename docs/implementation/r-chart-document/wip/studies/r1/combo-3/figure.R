library(ggplot2)
q <- data.frame(k=c(0,3,6,9,12,15,18), p=c(8,3,4,5,6,5,9))
fig <- ggplot(q,aes(k,p)) + geom_line(colour="#1E63A3",linewidth=.7) + geom_point(shape=17,colour="#BE493D",size=3) + scale_x_reverse() +
    labs(title="Lead time", x="Days before release", y="Forecast error (%)") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
