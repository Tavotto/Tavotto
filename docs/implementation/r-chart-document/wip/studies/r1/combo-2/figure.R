library(ggplot2)
q <- data.frame(k=c("M1","M2","M3","M4","M5"), p=c(7,4,5,8,6))
fig <- ggplot(q,aes(k,p,group=1)) + geom_point(colour="#D88D27",size=4.6) + geom_line(colour="#1E3553",linewidth=.7) +
    labs(title="Monthly index", x="Month", y="Index") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
