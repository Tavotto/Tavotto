library(ggplot2)
q <- data.frame(x=1:8, y=c(8,7,12,9,14,12,15,16), mm=c(1,3,2,2,3,1,2,3), ink=rep(c("#1E63A3","#087E77"),4))
fig <- ggplot(q,aes(x,y)) + geom_point(aes(colour=I(ink),size=I(mm))) +
    labs(title="Counting passes", x="Pass", y="Grains") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
