library(ggplot2)
d <- data.frame(item=c("Cat","Dog","Fox","Pony"), count=c(3,4,6,5))
p <- ggplot(d, aes(item,count)) + geom_col(fill="#48768F",width=.7) +
    geom_text(aes(label=count),vjust=-.4) + scale_y_continuous(limits=c(0,8)) + theme_minimal()
pdf.options(width=5.4,height=3.8)
print(p)
