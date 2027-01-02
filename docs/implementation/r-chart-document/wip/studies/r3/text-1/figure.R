library(ggplot2)
d <- data.frame(t=c("Coast","Marsh","Reef","Shelf"),n=c(24,13,16,22))
fig <- ggplot(d,aes(t,n)) + geom_col(width=.66,fill="#1E63A3") + geom_text(aes(label=n),vjust=-.35,size=3.6,colour="#1E3553") + scale_y_continuous(expand=expansion(mult=c(.03,.15))) +
    labs(title="Habitat counts", x="Site", y="Specimens") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
