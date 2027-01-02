library(ggplot2)
d <- data.frame(t=LETTERS[1:4],n=c(-3,5,7,-2))
fig <- ggplot(d,aes(t,n))+geom_col(fill="#1E63A3",width=.69)+geom_text(aes(label=n,hjust=ifelse(n>0,1.2,-.2)),colour="white",size=3.2)+coord_flip() +
    labs(title="Net change", x="Category", y="Change (g)") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
