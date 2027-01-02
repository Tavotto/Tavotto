library(ggplot2)
d <- data.frame(day=0:12, score=c(-1.2,-1.7,-.3,.8,1.55,2.35,1.6,1.1,.9,.3,.2,-.9,-1.55))
p <- ggplot(d, aes(day,score)) + geom_line(colour="#2D5976",linewidth=1.15) +
  labs(x="Day",y="Offset",title="Light response",subtitle="Difference from baseline",caption="Field trials, series 02") +
  theme_minimal() + theme(plot.title=element_text(face="bold",size=12),
                         plot.subtitle=element_text(face="italic",colour="#235975"),
                         plot.caption=element_text(face="bold.italic",hjust=0))
pdf.options(width = 6.1, height = 3.9)
print(p)
