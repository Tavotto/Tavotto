library(ggplot2)
d <- data.frame(k=c("甲","乙","丙","丁"),m=c(9,4,6,7),s=c(1.2,.8,.9,.6))
fig <- ggplot(d,aes(k,m)) + geom_col(width=.63,fill="#91C5BE") + geom_crossbar(aes(ymin=m-s,ymax=m+s),colour="#1E3553",width=.31,fill="white",linewidth=.55) +
    labs(title="温室增重", x="处理", y="干重 (g)") +
    theme_classic(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
