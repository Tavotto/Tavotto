library(ggplot2)
d <- data.frame(x=1:6,y=c(1,4,NA,9,-3,7))
p <- ggplot(d,aes(x,y)) + annotate("rect",xmin=2,xmax=4,ymin=-Inf,ymax=Inf,fill="#A5325466")+geom_line()
print(p)
