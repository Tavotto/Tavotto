library(ggplot2)
d <- data.frame(t=seq(as.Date("2023-11-01"), length.out=8,by="month"),v=c(6,9,12,11,13,20,22,17))
fig <- ggplot(d,aes(t,v))+geom_line(linewidth=.9,colour="#1E63A3") + geom_point(size=2.1,colour="#087E77") + scale_x_date(date_labels="%b",date_breaks="1 month") +
    labs(title="Stream counts", x="Survey", y="Samples") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
