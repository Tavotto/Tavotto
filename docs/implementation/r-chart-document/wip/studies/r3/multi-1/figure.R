library(ggplot2)
d <- data.frame(t=LETTERS[1:4],n=c(7,7,5,5),z=rep(c("a","b"),2))
fig <- ggplot(d,aes(t,n)) + geom_col(width=.66,fill="#1E63A3") + geom_text(aes(label=z),vjust=1.35,size=3.5,colour="white") +
    labs(title="Block letters", x="Block", y="Count") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
