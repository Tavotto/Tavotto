library(ggplot2)
d <- data.frame(k=c("五组","四组","三组","二组","一组"),n=c(6,8,-4,3,-3))
fig <- ggplot(d,aes(n,k)) + geom_col(orientation="y",width=.65,fill="#91C5BE",colour="#087E77",linewidth=.4) +
    labs(title="养分偏差", x="偏差量 (g)", y="组别") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
