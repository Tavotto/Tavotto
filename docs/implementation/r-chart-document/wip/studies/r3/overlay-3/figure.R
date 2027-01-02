library(ggplot2)
d <- data.frame(t=seq(0,10,2),n=c(4,6,8,9,7,6),e=c(.9,.5,.55,.6,.8,.6))
fig <- ggplot(d,aes(t,n)) + geom_col(width=1.22,fill="#91C5BE") + geom_errorbar(aes(ymin=n-e,ymax=n+e),width=.38,colour="#1E3553") + geom_point(size=2.6,colour="#BE493D") +
    labs(title="Field sampling", x="Distance (m)", y="Mean (mg)") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
