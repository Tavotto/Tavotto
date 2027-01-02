suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(t=seq(2,12),v=c(-.2,1,1,1.1,NA,3.2,2.5,4.7,3.8,4.1,3.9))
p <- ggplot(d,aes(t,v)) + geom_point(na.rm=TRUE,colour="#384966",size=2.5) +
    geom_smooth(method="lm", formula=y~x, n=31, na.rm=TRUE, fill="#5F87B9",colour="#255589",alpha=.38) +
    labs(title="Slope estimate",x="Dose",y="Response") + theme_classic()
print(p)
