library(ggplot2)
d <- data.frame(name=c("东站", "江北", "西门", "南山"),mass=c(-1.2,.1,2.4,1.4))
p <- ggplot(d,aes(name,mass)) + geom_col(width=.68,fill="#365C78") +
  labs(title="负值",x="站名",y="总变化") +
  theme_classic() + theme(axis.ticks.length=unit(0,"mm"),axis.ticks=element_line(lineend="round",linewidth=1.6))
pdf.options(width = 4.5, height = 3.8)
print(p)
