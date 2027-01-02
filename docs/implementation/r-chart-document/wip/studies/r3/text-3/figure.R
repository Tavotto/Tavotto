library(ggplot2)
d <- data.frame(t=c("A","B","C","D"),n=c(14,23,17,10),z=c("海湾","林缘","池塘","草地"))
fig <- ggplot(d,aes(t,n)) + geom_col(width=.66,fill="#1E63A3") + geom_text(aes(label=z),hjust=1.3,size=3.5,colour="white") + coord_flip() +
    labs(title="物种丰富度", x="样区", y="物种数") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
