library(ggplot2)
d <- read.csv("样本 数据/取样.csv")
fig <- ggplot(d,aes(t,n)) + geom_col(width=.66,fill="#1E63A3") +
    labs(title="复测记录", x="样本", y="均值") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
