library(ggplot2)
d <- data.frame(name=c("东站", "江北", "西门", "南山"),mass=c(-1.2,.1,2.4,1.4))
p <- ggplot(d,aes(name,mass)) + geom_col(width=.68,fill="#365C78") +
  labs(title="称重",x="样区",y="差值") +
  theme_linedraw() + theme(axis.text.x=element_blank(),axis.ticks.length.x=unit(6,"pt"))
pdf.options(width = 4.25, height = 3.2)
print(p)
