library(ggplot2)
d <- data.frame(t=seq(-6,6,by=2),n=c(-5,-2,3,8,9,7,4))
fig <- ggplot(d,aes(t,n)) + geom_col(width=1.35,fill="#087E77") +
    labs(title="Lag response", x="Lag (weeks)", y="Change (mm)") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
