library(ggplot2)
d <- data.frame(cat = rep(c("A","B","C"),2),group=rep(c("ctrl","treat"),each=3), value=c(3,4,2,6,1,5))
p <- ggplot(d,aes(cat,value,fill=group)) + geom_col(position="dodge") +
  labs(title='Trial "A" $x^{2}$',subtitle='Batch \\ line',caption='Fig 2: 5%', x='$n^{2}$', y='Cost $5') +
  scale_x_discrete(labels=c('A$1','B_2','C#3'))
print(p)
