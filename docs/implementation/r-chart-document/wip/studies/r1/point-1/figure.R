library(ggplot2)
q <- data.frame(h=c(11,15,20,22,24,27,32,34,40,43,44,47),l=c(6,10,9,14,10,13,16,12,19,21,17,23))
fig <- ggplot(q,aes(h,l)) + geom_point(colour="#1E63A3",size=2.8) +
    labs(title="Leaf allometry", x="Stalk height (cm)", y="Blade length (cm)") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
