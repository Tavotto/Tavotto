library(ggplot2)
d <- data.frame(t=rep(2019:2022,each=3),place=rep(c("From air","From soil","Loss"),4),
              n=c(7,5,-8,9,6,-5,10,2,-7,4,10,-9))
fig <- ggplot(d,aes(factor(t),n,fill=place)) + geom_col(width=.67) +
            scale_fill_manual(name="Path",values=c("#1E63A3","#8FCABE","#D88D27")) +
    labs(title="Carbon balance", x="Year", y="Change (mg)") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
