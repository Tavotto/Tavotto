library(ggplot2)
set.seed(210)
z <- data.frame(a=factor(rep(c("A$","B_1","C%","X"),c(1,2,5,8)),levels=c("X","B_1","A$","C%")),
 v=c(2,-2,1,3,3,3,3,3,0,-5,5,-1,-1,.3,.7,12))
p <- ggplot(z,aes(a,v)) + geom_boxplot(fill="skyblue2",colour="grey20") + labs(title="Measurements") + theme_bw()
print(p)
