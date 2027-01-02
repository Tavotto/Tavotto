library(ggplot2)
d <- data.frame(site=rep(c("A","B","C","D"),c(8,10,5,7)),group=rep(c('n_"x"%','y_$z$','y_$z$'),10))
fig <- ggplot(d,aes(site,fill=group)) + geom_bar(width=.62) + scale_fill_manual(name="Tag",values=c("#087E77","#D88D27")) +
    labs(title="Tags by site", x="Reach", y="Tags") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
