library(ggplot2)
d <- data.frame(name=letters[1:5], count=c(-.16,.48,.02,.4,.07))
p <- ggplot(d, aes(name,count)) + geom_col(fill="#749761",width=.52) +
    geom_errorbar(aes(ymin=count-.2,ymax=count+.3),width=.22) +
    labs(title="Difference by area") + theme(plot.title=element_text(size=10))
pdf.options(width=5.8,height=3.87)
print(p)
