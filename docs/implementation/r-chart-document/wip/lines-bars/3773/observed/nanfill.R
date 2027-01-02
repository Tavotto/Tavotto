library(ggplot2)
d <- data.frame(x=rep(letters[1:2],2),y=c(2,3,1,4),g=c("A","A",NA,NA))
p <- ggplot(d, aes(x,y,fill=g)) + geom_col(position="dodge")
print(p)
