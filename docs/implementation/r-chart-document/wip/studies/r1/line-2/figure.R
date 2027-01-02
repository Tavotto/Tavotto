library(ggplot2)
s <- data.frame(t=as.Date("2024-12-12")+c(0,4,11,16,20,32,48), c=c(17,20,14,11,18,12,9))
fig <- ggplot(s, aes(t,c)) + geom_line(colour="#087E77",linewidth=.95) +
    scale_x_date(date_breaks="2 weeks",date_labels="%m-%d") +
    labs(title="河道溶氧观测", x="观测日期", y="溶氧量 (mg/L)") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
