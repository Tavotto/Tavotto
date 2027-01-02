library(ggplot2)
d <- data.frame(name=rep(c("A","B"),3),v=c(1,4,2,5,6,3),k=rep(c("red","blue","green"),each=2))
p <- ggplot(d,aes(name,v,fill=k))+geom_col(position="dodge")
print(p)
