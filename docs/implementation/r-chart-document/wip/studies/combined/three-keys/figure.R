library(ggplot2)
z <- data.frame(fruit=rep(letters[1:3],each=2),n=c(1,3,3,4,5,.2),g=rep(c("south","north"),3))
p <- ggplot(z, aes(fruit, n)) + geom_col(aes(fill=g),position=position_dodge(.7),width=.62) +
 geom_errorbar(aes(ymin=n-.5,ymax=n+.25,colour=g),width=.1,position=position_dodge(.7)) + geom_hline(yintercept=3.3) + theme_bw() + labs(title="Yield",colour="Group",fill="Group") + theme(legend.position="bottom")
print(p)
