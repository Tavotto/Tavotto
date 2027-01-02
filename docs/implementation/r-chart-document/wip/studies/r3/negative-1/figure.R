library(ggplot2)
d <- data.frame(t=c("Jan","Feb","Mar","Apr","May"),n=c(-7,-2,0,4,9))
fig <- ggplot(d,aes(t,n)) + geom_col(width=.73,fill="#774785") + scale_x_discrete(limits=d$t) +
    labs(title="Net snowmelt", x="Month", y="Balance (cm)") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
