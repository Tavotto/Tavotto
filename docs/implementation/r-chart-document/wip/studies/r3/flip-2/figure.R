library(ggplot2)
d <- data.frame(t=rep(c("D1","D2","D3","D4"),each=2),
         place=rep(c("Deep","Surface"),4),n=c(15,11,21,13,23,17,17,15))
fig <- ggplot(d,aes(t,n,fill=place)) + geom_col(width=.78,position="dodge") + scale_fill_manual(name="Zone",values=c("#1E63A3","#91C5BE")) + coord_flip() +
    labs(title="Wave events", x="Date", y="Events") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
