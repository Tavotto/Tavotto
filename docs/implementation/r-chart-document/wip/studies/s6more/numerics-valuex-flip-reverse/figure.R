library(ggplot2)
u <- c(21, -22, -6.5, -5, -3, -1, -0.5, 0, 0.1, 0.2, 0.55, 1.8, 2.1, 2.2, 2.5, 5, 6, 24)
v <- c(33, -11, -3.6, -1.25, 0, 1.1, 1.15, 1.3, 1.5, 1.7, 2.3, 2.7, 3.25, 3.3, 4, 4.05, 4.15, 8, 9.2, -27, NA)
z <- data.frame(arm=rep(c("Second","First"), c(length(u),length(v))), rate=c(u,v))
z$arm <- factor(z$arm,levels=c("Second","First"))
fig <- ggplot(z,aes(rate,arm)) +
 geom_boxplot(fill="#3DA984",colour="#612056",linewidth=.65,
              outlier.colour="#CE562D",outlier.size=2.2,staplewidth=.53,
              varwidth=TRUE,na.rm=TRUE) +
 labs(title="Change by treatment",caption="Asymmetric intervals") +
 theme_bw() + scale_x_reverse() + coord_flip()
print(fig)
