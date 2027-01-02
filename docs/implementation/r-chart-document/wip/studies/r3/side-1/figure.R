library(ggplot2)
d <- data.frame(t=c("Coast","Marsh","Reef","Shelf"),n=c(24,13,16,22))
fig <- ggplot(d,aes(n,t)) + geom_col(orientation="y",width=.72,fill="#087E77") +
    labs(title="Juveniles by habitat", x="Juveniles", y="Site") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
