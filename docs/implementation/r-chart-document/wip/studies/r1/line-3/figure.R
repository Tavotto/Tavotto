library(ggplot2)
s <- data.frame(time=rep(1:7,2), pH=c(4.1,4.8,5.8,6.6,6.1,5.8,5.9,4.4,4.6,4.9,5.1,5.2,5.6,5.4),
        batch=rep(c('A_"x"%','B_$y$'),each=7))
fig <- ggplot(s, aes(time,pH,colour=batch)) + geom_line(linewidth=.8) +
            scale_colour_manual(values=c("#774785","#1E63A3"),name="Batch") +
    labs(title="Buffer response", x="Elapsed time (min)", y="pH") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
