library(ggplot2)
d <- data.frame(t=c("A","B","C","D"),n=c(-3,7,4,-6),p=c(-2,5,6,-4))
fig <- ggplot(d,aes(t,n)) + geom_col(width=.61,fill="#1E63A3") + geom_point(aes(y=p),colour="#D88D27",size=3) +
    labs(title="Yield difference", x="Site", y="Difference (kg)") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
