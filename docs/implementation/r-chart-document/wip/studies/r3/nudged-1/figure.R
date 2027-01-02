library(ggplot2)
d <- data.frame(t=c(1,2,4,6),s=c(4,3,7,8),a=c("A","B","A",NA))
fig <- ggplot(d,aes(t,s))+geom_col(fill="#774785",width=.62)+geom_text(aes(label=a),nudge_x=.08,hjust=0,vjust=-.3,na.rm=TRUE) +
    labs(title="Net gain", x="Day", y="Current (A)") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
