library(ggplot2)
d <- data.frame(region=c("东岸","南口","北岸","老城","西湾"),change=c(29,8,-14,-17,33))
p <- ggplot(d, aes(region, change)) + geom_col(width=.6,fill="#165574") +
   labs(title="2025 年度对比", x="区域 Area",y="户数 Households") + theme_classic() +
   theme(plot.title=element_text(face="bold",colour="#174663"),
         axis.title=element_text(face="bold"),
         axis.text.x=element_text(face="bold",angle=38,hjust=1,vjust=.95))
pdf.options(width = 5.6, height = 3.7)
print(p)
