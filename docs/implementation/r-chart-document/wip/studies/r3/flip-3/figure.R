library(ggplot2)
d <- data.frame(t=c("East","North","South","West"),n=c(-3.5,5.2,2.9,-1.7))
fig <- ggplot(d,aes(t,n)) + geom_col(width=.66,fill="#1E63A3") + coord_flip() +
    labs(title="Isotope shift", x="Aspect", y="Delta (‰)") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
