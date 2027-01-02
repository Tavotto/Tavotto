library(ggplot2)
z <- data.frame(v=c(-3,-1,-.3,0,0,0,1,4,5),w=c(1,8,3,1,2,1,9,4,2))
p <- ggplot(z,aes(v,weight=w)) + geom_density(bw=1.2,alpha=.38,fill="#8DBC94",colour="#154352",n=129) + labs(title="Measurements") + theme_bw()
print(p)
