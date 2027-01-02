library(ggplot2)
d <- data.frame(t=factor(c("早晨","中午","傍晚","夜间"),levels=c("早晨","中午","傍晚","夜间")),v=c(12,16,11,8))
fig <- ggplot(d,aes(t,v,group=1))+geom_line(linewidth=.75,colour="#1E63A3") +
    labs(title="日内变化", x="时段", y="气温（℃）") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
