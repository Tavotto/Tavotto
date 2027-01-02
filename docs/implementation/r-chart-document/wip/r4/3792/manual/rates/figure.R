library(ggplot2)
units <- c("$4", "50%", "7_2", '2"')
d <- data.frame(term=rep(c("Early","Midday","Late"),4),
                unit=factor(rep(units,each=3),levels=units),
                error=c(2,1,-.5, 1.6,NA,-.5, 1,.9,-.3, 2.1,.2,-1.1))
p <- ggplot(d,aes(term,error,fill=unit)) +
     geom_col(position="dodge", na.rm=TRUE) +
     scale_x_discrete(labels=c("Early","","Late")) +
     labs(title="Quarterly error by unit",x="Samples", y="Deviation") +
     theme_bw() + theme(axis.text.x=element_text(angle=-26, hjust=.15))
pdf.options(width=6.6,height=3.8)
print(p)
