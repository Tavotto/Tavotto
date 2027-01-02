suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(t=c(1,2,3,6,10,13,35,100),z=c(-.3,-.2,.9,1.1,1.6,2,2,2.01))
p <- ggplot(d,aes(t,z)) +
    annotate("rect",xmin=-Inf,xmax=Inf,ymin=-1,ymax=.5,fill="#D3CB66",alpha=.37) +
    geom_point(colour="#416152",size=2.8) +
    geom_smooth(method="lm",formula=y~x,colour="#62315B",n=42,se=FALSE) +
    scale_x_log10() + theme_minimal()
print(p)
