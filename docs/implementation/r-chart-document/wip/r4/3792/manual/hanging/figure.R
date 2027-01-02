library(ggplot2)
d <- data.frame(name=c("东站", "江北", "西门", "南山"),mass=c(-1.2,.1,2.4,1.4))
p <- ggplot(d,aes(name,mass)) + geom_col(width=.68,fill="#365C78") +
   labs(x="站点", y="变化量 (μg)", title="各地观测") +
   scale_x_discrete(labels=c("东站\n1 号","南山\n2 号","江北\n3 号","西门\n4 号")) +
   theme_linedraw() +
   theme(axis.text.y=element_text(angle=-24,hjust=1,vjust=.54),
         axis.text.x=element_text(angle=63,hjust=1,vjust=.7))
pdf.options(width = 6, height = 4)
print(p)
