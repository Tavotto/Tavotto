library(ggplot2)
m <- data.frame(t=0:6,y=c(-2,-4,0,1,6,3,7))
fig <- ggplot(m,aes(t,y))+geom_point(size=3,colour="#BE493D") + geom_step(direction="hv",colour="#1E3553") + scale_x_reverse() + scale_y_reverse() +
    labs(title="Reversed series", x="Time", y="Offset") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
