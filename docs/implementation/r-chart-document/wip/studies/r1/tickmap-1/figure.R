library(ggplot2)
d <- data.frame(time = factor(c("dawn","noon","night"),levels=c("dawn","morning","noon","dusk","night")),
                            flow=c(16,24,12))
fig <- ggplot(d,aes(time,flow,group=1)) + geom_line(linewidth=.9,colour="#1E63A3") +
       geom_point(size=2.8,colour="#1E3553") +
       scale_x_discrete(drop=FALSE,breaks=c("night","morning","dawn"),labels=c("夜间","上午","黎明")) +
    labs(title="季节径流", x="观测时段", y="水量") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
