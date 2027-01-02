suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(trial=rep(c("one","two","three"),c(5,4,6)), change=c(-3,-3,-1,-1,2,-3,-1,1,1,-3,-3,-2,-2,-1,4))
p <- ggplot(d,aes(trial,change)) +
    geom_boxplot(fill="#84ABA4",colour="#113E45",width=.5) +
    geom_point(colour="#C87631",size=2.8,alpha=.8) + theme_bw()
print(p)
