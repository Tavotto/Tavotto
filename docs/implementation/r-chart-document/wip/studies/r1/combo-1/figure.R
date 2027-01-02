library(ggplot2)
q <- data.frame(k=rep(1:5,2), p=c(1,4,5,7,10,3,3.5,3.4,6,6.1), zone=rep(c("Basin","Ridge"),each=5))
fig <- ggplot(q,aes(k,p,colour=zone)) + geom_line(linewidth=.8) + geom_point(size=2.8) +
            scale_colour_manual(name="Zone",values=c("#1E63A3","#BE493D")) +
    labs(title="Rainfall by zone", x="Round", y="Rainfall (mm)") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
