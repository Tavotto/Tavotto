library(ggplot2)
d <- data.frame(x=rep(letters[1:3],each=2),y=c(1,2.5,4,4.2,-2,-1),g=rep(c("One","Two"),3))
dodge <- position_dodge(.69)
p <- ggplot(d,aes(x,y,group=g)) +
 geom_col(aes(fill=g),position=dodge,width=.6) +
 geom_errorbar(aes(ymin=y-.46,ymax=y+.37,colour=g),position=dodge,width=.28,linewidth=.84) +
 labs(title="Estimates",colour="Group",fill="Group") + theme_bw()
print(p)
