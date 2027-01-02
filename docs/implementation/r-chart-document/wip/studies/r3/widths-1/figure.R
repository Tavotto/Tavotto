library(ggplot2)
d <- data.frame(a=rep(c("East","West"),each=9),v=c(.1,.3,.45,.6,.8,1.1,1.3,2,4,.2,.3,.6,.8,1.1,1.3,2.2,3,4.8))
fig <- ggplot(d,aes(v,fill=a))+geom_histogram(breaks=c(0,.5,1,1.5,3,5)) +
    labs(title="Adaptive bins", x="Distance (m)", y="Count") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
