library(ggplot2)
s <- data.frame(k=factor(c("I","II","III","IV","V","VI"), levels=c("I","II","III","IV","V","VI")), n=c(1,3,4,6,3,2))
fig <- ggplot(s,aes(k,n,group=1)) + geom_step(direction="vh",colour="#774785",linewidth=1) +
    labs(title="Pump stages", x="Stage", y="Pumps online") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
