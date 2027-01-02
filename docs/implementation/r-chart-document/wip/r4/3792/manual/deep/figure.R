library(ggplot2)
d <- data.frame(hour=c(0,1,2,3,5,8,13,16,18,21),rise=c(-1.2,.4,.18,NA,1.6,1.7,3.4,.7,-.8,-.24))
p <- ggplot(d,aes(hour,rise)) + geom_point(size=3,na.rm=TRUE,colour="#345D7C") +
   theme_void() + labs(title="Thirteen hours after low tide") +
   theme(plot.title=element_text(size=10,colour="#294B74",hjust=.5))
pdf.options(width = 5.55, height = 3.25)
print(p)
