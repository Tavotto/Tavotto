library(ggplot2)
d <- data.frame(x=c(1,2,3,4), y=c(2,4,5,3), team=c("East","West","East","West"))
p <- ggplot(d, aes(x,y)) + geom_point(aes(colour=team), size=3) +
     annotate("text",x=c(1.4,3.8), y=c(3,4), label=c("Road","Road"), colour="#186926") +
     theme_void() + labs(title="Road")
print(p)
