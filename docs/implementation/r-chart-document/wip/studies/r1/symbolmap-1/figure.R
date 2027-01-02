library(ggplot2)
d <- data.frame(t=c(0,.5,1.25,1.4,3,5),y=c(.8,.6,.7,.4,.3,.5),xsize=rep(c(2,3),3),
       opa=seq(.4,.9,length.out=6),ink=rep(c("#1E63A3","#087E77"),3),kind=c(15,16,17,16,17,15))
fig <- ggplot(d,aes(t,y,group=1))+geom_point(aes(size=I(xsize),alpha=I(opa),shape=I(kind),colour=I(ink))) +
    labs(title="Pulse decay", x="Time (s)", y="Intensity") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
