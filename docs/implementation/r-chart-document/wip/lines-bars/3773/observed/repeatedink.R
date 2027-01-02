library(ggplot2)
d <- data.frame(x=c("A","B"),y=c(3,5))
p <- ggplot(d,aes(x,y)) + geom_col(fill="#EECC88") +
     geom_linerange(data=rbind(d,d),aes(ymin=y-2,ymax=y-.5),colour="#003366",linewidth=3,alpha=.5)
print(p)
