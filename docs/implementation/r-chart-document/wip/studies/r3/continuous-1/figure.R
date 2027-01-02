library(ggplot2)
d <- data.frame(t=c(.5,1.5,3,5,6,8),n=c(10,13,21,17,13,15))
fig <- ggplot(d,aes(t,n)) + geom_col(width=.66,fill="#1E63A3") +
    labs(title="Recovery curve", x="Hours", y="Recovered mass (g)") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
