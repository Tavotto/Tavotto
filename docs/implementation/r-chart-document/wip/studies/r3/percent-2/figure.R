library(ggplot2)
d <- data.frame(t=rep(c("冬季","春季","夏季","秋季"),2),place=rep(c("叶片","根部"),each=4),n=c(4,15,18,7,8,7,4,9))
fig <- ggplot(d,aes(t,n,fill=place)) + geom_col(position=position_fill(reverse=TRUE),width=.68) +
            scale_fill_manual(name="组织",values=c("#087E77","#D88D27")) +
    labs(title="养分分配", x="采样季节", y="比重") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
