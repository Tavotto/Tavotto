library(ggplot2)
s <- data.frame(day=1:8,n=c(2,8,14,26,52,65,87,145))
fig <- ggplot(s,aes(day,n)) + geom_point(size=2.2,colour="#1E63A3") + scale_y_log10() +
    labs(title="Counts", x="Day", y="Individuals") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
