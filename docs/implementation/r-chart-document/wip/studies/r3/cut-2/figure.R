library(ggplot2)
d <- data.frame(t=LETTERS[1:4],n=c(4,7,8,10))
fig <- ggplot(d,aes(t,n))+geom_col()+geom_text(aes(label=n),vjust=-2.3)+coord_cartesian(clip="off") +
    labs(title="Clipped", x="Day", y="Load") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
