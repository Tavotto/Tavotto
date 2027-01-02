library(ggplot2)
d <- data.frame(k=c(1,2,4,5),m=c(4.2,5.6,5.1,7.1),s=c(.7,.4,.9,.6))
fig <- ggplot(d,aes(k,m)) + geom_col(width=.63,fill="#91C5BE") + geom_crossbar(aes(ymin=m-s,ymax=m+s),colour="#1E3553",width=.31,fill="white",linewidth=.55) +
    labs(title="Signal recovery", x="Elapsed time (h)", y="Signal (mV)") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
