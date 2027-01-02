library(ggplot2)
d <- data.frame(t=c("Coast","Marsh","Reef","Shelf"),n=c(24,13,16,22))
fig <- ggplot(d,aes(t,n)) + geom_col(width=.66,fill="#1E63A3") + coord_flip() +
    labs(title="Coral counts", x="Habitat", y="Colonies") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
