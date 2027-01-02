library(ggplot2)
d <- data.frame(t=rep(c("D1","D2","D3","D4"),each=2),
         place=rep(c("Deep","Surface"),4),n=c(15,11,21,13,23,17,17,15))
fig <- ggplot(d,aes(t,n,fill=place)) + geom_col(width=.66,position="fill") +
        scale_y_continuous(labels=scales::label_percent()) + scale_fill_manual(name="Zone",values=c("#774785","#91C5BE")) +
    labs(title="Depth fraction", x="Deployment", y="Share") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
