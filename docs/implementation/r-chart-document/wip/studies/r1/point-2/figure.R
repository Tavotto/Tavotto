library(ggplot2)
q <- data.frame(c=c(.1,.25,.5,1,2,3.5,7,10,25,55,70),a=c(.6,2,1.5,4,NA,7,10,22,25,45,48))
fig <- ggplot(q,aes(c,a)) + geom_point(shape=15,alpha=.7,size=3,colour="#BE493D",na.rm=TRUE) + scale_x_log10() + scale_y_log10() +
    labs(title="Dilution series", x="Dose (µM)", y="Signal (AU)") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
