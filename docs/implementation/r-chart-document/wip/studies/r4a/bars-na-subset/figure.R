library(ggplot2)
z <- data.frame(x=rep(letters[1:3],each=4),v=seq(-2,9),g=rep(c("test",NA,"NA","ref"),3))
p <- ggplot(z,aes(x,v,fill=g))+geom_col(position="dodge",width=.84)+theme_bw()+labs(title="Missing values")+scale_fill_discrete(breaks=c("ref","test"),na.value="#A64C96")
print(p)
