library(ggplot2)
d <- data.frame(x=c("A","B"),y=c(3,5))
p <- ggplot(d,aes(x,y)) + geom_col(fill="#EECC88") +
     geom_pointrange(aes(y=y-1,ymin=y-2,ymax=y-.2),colour="#003366",
                     shape=4,size=1.2,linewidth=2,stroke=1.5,alpha=.5) +
     coord_flip()
print(p)
