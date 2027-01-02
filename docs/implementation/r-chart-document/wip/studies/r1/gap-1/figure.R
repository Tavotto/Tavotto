library(ggplot2)
q <- data.frame(k=rep(letters[1:6],2), p=c(1,3,NA,7,10,9,3,3.5,3.4,6,6.1,6.2),
            zone=rep(c('North_"a"%','South_$b$'),each=6))
fig <- ggplot(q,aes(k,p,colour=zone,group=zone)) + geom_line(linewidth=.8,na.rm=TRUE) + geom_point(size=3,na.rm=TRUE) + labs(colour="Zone") +
    labs(title="Light regime", x="Phase", y="Relative light") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
