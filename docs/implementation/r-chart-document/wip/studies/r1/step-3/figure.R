library(ggplot2)
s <- data.frame(t=c(0,.5,2,4,6,10,20), n=c(2,1,-3,-4,0,1,3))
fig <- ggplot(s,aes(t,n)) + geom_step(direction="mid",colour="#087E77",linewidth=1) +
    labs(title="温差记录", x="时间（小时）", y="温差（℃）") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
