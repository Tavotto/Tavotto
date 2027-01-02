library(ggplot2)
z <- data.frame(x=c("March","April","July","December"),v=c(-2.1,3,5,4))
p <- ggplot(z,aes(x,v)) + geom_col(fill="#2E8077",width=.58) +
 labs(title="Reporting window",x="Month",y="Near zero") + theme_bw() + scale_x_discrete(position="top") + scale_y_continuous(position="right")
print(p)
