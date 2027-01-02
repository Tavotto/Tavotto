library(ggplot2)
d <- data.frame(k=c("A","B","C","D"),m=c(8,5,12,7),e=c(.9,.5,.8,1.2),other=c(6.4,3.8,9.5,5.25))
fig <- ggplot(d,aes(k,m)) + geom_col(width=.65,fill="#91C5BE") +
       geom_pointrange(aes(ymin=m-e,ymax=m+e),colour="#1E3553",size=.7,linewidth=.7) +
       geom_point(aes(y=other),size=2.2,colour="#C54032") +
    labs(title="Repeated surveys", x="Transect", y="Density") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
