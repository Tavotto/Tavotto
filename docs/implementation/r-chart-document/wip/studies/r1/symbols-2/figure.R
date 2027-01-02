library(ggplot2)
d <- data.frame(w=rep(2:5,2),m=c(3,3.5,4,5,4.7,4.6,5.1,4.5),variant=rep(c("Alpha","Beta"),each=4))
fig <- ggplot(d,aes(w,m,shape=variant,colour=variant)) + geom_point(size=2.9) + scale_shape_manual(values=c(15,17)) +
    labs(title="Growth by variant", x="Week", y="Mass (g)") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
