library(ggplot2)
d <- data.frame(hour=rep(0:8,2),h=c(NA,1,2,NA,NA,5,7,5,NA,NA,5,8,4,6,5,1,NA,NA),
         place=rep(c("Air","Sediment"),each=9))
fig <- ggplot(d,aes(hour,h,colour=place)) + geom_line(linewidth=.8,na.rm=TRUE) + geom_point(size=2,na.rm=TRUE) +
    labs(title="Tracer sampling", x="Hours", y="Fraction") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
