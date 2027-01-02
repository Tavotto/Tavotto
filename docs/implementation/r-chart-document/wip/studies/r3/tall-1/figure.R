library(ggplot2)
d <- data.frame(k=LETTERS[1:4],m=c(6,8,4,7),s=c(.8,.6,1.2,.9))
fig <- ggplot(d,aes(k,m)) + geom_col(width=.66) + geom_errorbar(aes(ymin=m-s,ymax=m+s),width=.2) +
    labs(title="Linear response", x="Set", y="Output") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
