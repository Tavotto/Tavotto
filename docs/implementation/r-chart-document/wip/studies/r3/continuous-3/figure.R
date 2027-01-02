library(ggplot2)
d <- data.frame(t=rep(c(3,6,12,15),each=2),place=rep(c("Low","High"),4),n=c(2,5,4,8,7,9,10,12))
fig <- ggplot(d,aes(t,n,fill=place)) + geom_col(width=2.5,position="dodge") + scale_fill_manual(name="Dose",values=c("#774785","#D88D27")) +
    labs(title="Nitrogen uptake", x="Hours", y="Uptake (mg)") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
