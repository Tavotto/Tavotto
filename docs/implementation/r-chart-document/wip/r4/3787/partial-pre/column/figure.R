library(ggplot2)
d <- data.frame(id=c("June","May","September","November"),nr=c(-5,0,12,6))
p <- ggplot(d, aes(id,nr)) + geom_col(fill="#3484A1",width=.8) +
    labs(title="Rainfall anomaly") + theme_minimal()
pdf.options(width=5.32,height=3.27)
print(p)
