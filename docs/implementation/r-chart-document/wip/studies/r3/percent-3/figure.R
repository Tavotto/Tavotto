library(ggplot2)
d <- data.frame(t=rep(LETTERS[1:4],c(10,12,14,9)),sector=rep(c("High","Low","Mid","Mid","Low"),9))
fig <- ggplot(d,aes(t,fill=sector)) + geom_bar(position="fill",width=.58) + scale_fill_manual(name="Index",values=c("#1E63A3","#D88D27","#91C5BE")) +
    labs(title="Canopy index", x="Plot", y="Proportion") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
