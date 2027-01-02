library(ggplot2)
samples <- data.frame(day=as.Date("2026-12-01")+c(13,5,21,31), y=c(3.7,4.3,6.2,2.4),
                      label=c("P","T","X","Z"))
fig <- ggplot(samples,aes(day,y)) + geom_col(width=5,fill="#367B6C") +
  geom_text(aes(y=y+.65,label=label),size=3.5) +
  scale_x_date(breaks=sort(samples$day),date_labels="%m/%d") +
  scale_y_continuous(limits=c(0,8)) + theme_bw() + labs(x="Day",y="Level") + coord_flip()
print(fig)
