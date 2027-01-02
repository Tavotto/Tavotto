library(ggplot2)
d <- data.frame(v=c(-4,-3.3,-2,-1.9,-1.5,-1.3,-.9,-.7,-.33,-.1,0,.1,.4,.5,.9,1,1.3,1.6,2,2.2,3))
fig <- ggplot(d,aes(v)) + geom_histogram(bins=8,fill="#774785") +
    labs(title="Residual spread", x="Residual", y="Count") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
