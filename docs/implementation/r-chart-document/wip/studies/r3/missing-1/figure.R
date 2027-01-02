library(ggplot2)
d <- data.frame(t=LETTERS[1:5],n=c(6,NA,8,-7,4))
fig <- ggplot(d,aes(t,n)) + geom_col(na.rm=TRUE,width=.66,fill="#1E63A3") +
    labs(title="Partial records", x="Trial", y="Residual") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
