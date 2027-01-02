library(ggplot2)
d <- data.frame(k=LETTERS[1:4],m=c(6,8,4,7),s=c(.8,.6,1.2,.9))
fig <- ggplot(d,aes(k,m)) + geom_col(width=.63,fill="#91C5BE") + geom_pointrange(aes(ymin=m-s,ymax=m+s),colour="#1E3553",size=.8,linewidth=.6) +
    labs(title="Mean response", x="Treatment", y="Response (AU)") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
