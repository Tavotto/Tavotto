suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=1:7,y=1:7)
p <- ggplot(d,aes(x,y)) + geom_point() + geom_abline(slope=1.4,intercept=-1) + scale_y_log10()
print(p)
