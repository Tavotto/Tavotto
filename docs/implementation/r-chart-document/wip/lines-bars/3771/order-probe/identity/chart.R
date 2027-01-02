library(ggplot2)
d <- data.frame(t=c(1,1,2,2,3,3), y=c(2,2,0,0,1,1), id=c("B","A","A","B","B","A"))
p <- ggplot(d, aes(t, y, colour=id)) + geom_point(aes(shape=id),size=4,alpha=.6) + scale_colour_manual(values=c(A="#315068",B="#A34465"),breaks=c("B","A")) + scale_shape_manual(values=c(A=17, B=19),breaks=c("B","A"))
print(p)
