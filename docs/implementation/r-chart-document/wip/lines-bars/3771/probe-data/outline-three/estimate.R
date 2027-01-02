library(ggplot2)
d <- data.frame(site=c("West","North","East"), delta=c(-2.5,4.0,-1.75))
p <- ggplot(d,aes(site,delta)) +
     geom_col(fill="transparent",colour="#283950",width=.68,linewidth=.45) +
     labs(title="Changes by station")
print(p)
