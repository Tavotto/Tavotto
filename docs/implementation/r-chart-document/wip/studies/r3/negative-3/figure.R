library(ggplot2)
d <- data.frame(t=rep(c("Jun","Jul","Aug"),each=2),place=rep(c("Clay","Sand"),3),n=c(-7,4,-6,-1,2,3))
fig <- ggplot(d,aes(t,n,fill=place)) + geom_col(width=.77,position="dodge") + scale_fill_manual(values=c("#1E63A3","#D88D27"),name="Soil") +
    labs(title="Soil residuals", x="Month", y="Difference (%)") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
