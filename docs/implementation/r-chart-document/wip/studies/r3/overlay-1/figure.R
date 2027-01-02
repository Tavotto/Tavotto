library(ggplot2)
d <- data.frame(t=c("A","B","C","D"),n=c(15,10,18,12))
        v <- data.frame(t=rep(d$t,each=3),n=c(13,15,17,8,10,12,16,19,19,9,12,15))
fig <- ggplot(d,aes(t,n)) + geom_col(width=.65,fill="#91C5BE") + geom_point(data=v,colour="#1E3553",size=2.4) +
    labs(title="Leaf gas exchange", x="Plot", y="Rate (µmol/s)") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
