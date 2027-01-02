library(ggplot2)
d <- data.frame(x=c("C","B","C","B"), y=c(3.4,2.3,5.1,3.5),
                trial=factor(c("B","A","A","B"),levels=c("A","B")))
fig <- ggplot(d, aes(x,y,fill=trial)) +
  geom_col(colour="#26535F",position="stack",linewidth=.82,width=.78) +
  scale_fill_manual(values=c(A="#8AB9CF",B="#E9AD57")) + theme_classic() +
  labs(title="Samples by arm",x="Batch",y="Amount") + coord_flip()
print(fig)
