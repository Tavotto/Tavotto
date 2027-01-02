library(ggplot2)
s <- data.frame(t=c(0,3,6,13,15,16,21,25,29,34,38),n=c(30,28,27,23,20,17,14,13,8,6,5))
fig <- ggplot(s,aes(t,n)) + geom_step(direction="hv",colour="#1E63A3",linewidth=.75) +
    labs(title="Devices still active", x="Days since release", y="Count") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
