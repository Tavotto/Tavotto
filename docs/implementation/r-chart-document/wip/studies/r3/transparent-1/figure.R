library(ggplot2)
d <- data.frame(a=rep(c("East","West"),each=10),v=c(1,1,1,1,2,2,2,3,3,4,1,2,3,3,3,4,4,4,4,4))
fig <- ggplot(d,aes(v,fill=a)) + geom_histogram(binwidth=1,boundary=.5,alpha=.45,position="identity") + scale_fill_manual(name="Bank",values=c("#1E63A3","#BE493D")) +
    labs(title="River stations", x="Diameter (mm)", y="Count") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
