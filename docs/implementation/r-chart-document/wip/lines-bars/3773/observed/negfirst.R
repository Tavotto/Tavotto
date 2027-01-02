library(ggplot2)
d <- data.frame(x=letters[1:4],v=c(-1,-2,0,4))
p <- ggplot(d,aes(x,v))+geom_col()
print(p)
