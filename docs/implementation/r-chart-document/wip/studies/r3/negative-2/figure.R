library(ggplot2)
d <- data.frame(t=LETTERS[1:5],n=c(-12,-6,-9,-8,-15))
fig <- ggplot(d,aes(t,n)) + geom_col(width=.66,fill="#1E63A3") +
    labs(title="Oxygen drawdown", x="Incubator", y="Change (µmol)") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
