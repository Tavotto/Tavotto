library(ggplot2)
d <- data.frame(x=c("A","B","C","D"),y=c(1,2,3,4))
p <- ggplot(d,aes(x,y)) + geom_col() + scale_y_continuous(limits=c(0,8)) +
  geom_text(aes(label=paste0("upturn",x),angle=c(0,33,90,-20)), size=4,vjust=-.4,colour="#B24718")
print(p)
