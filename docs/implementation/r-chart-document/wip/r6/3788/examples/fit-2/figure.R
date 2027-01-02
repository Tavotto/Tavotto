suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(x=0:17,z=c(4,5,5,7,8,9,10,9,8,7,7,6,5,3,3,3.1,2,3))
p <- ggplot(d,aes(x,z)) +
    geom_point(colour="#A55E2C",size=1.8) +
    geom_smooth(method="loess",formula=y~x,n=49,span=.75) + theme_minimal()
print(p)
