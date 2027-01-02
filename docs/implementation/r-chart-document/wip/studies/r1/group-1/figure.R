library(ggplot2)
q <- data.frame(k=rep(1:5,2), p=c(5,7,12,21,30,8,12,14,16,17),a=rep(c("Chamber","Field"),each=5))
fig <- ggplot(q,aes(k,p,colour=a,linetype=a)) + geom_line(linewidth=.8) + labs(colour="Site",linetype="Site") +
    labs(title="Daily flux", x="Day", y="Flux") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
