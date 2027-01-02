suppressPackageStartupMessages(library(ggplot2))
set.seed(73102L)
g <- factor(rep(c('A$1','B_2%'), each=3), levels=c('A$1','B_2%'))
d <- data.frame(day=rep(c('I','II','III'),2),value=c(-3.2,2.8,5.3,3.1,0,2.8),arm=g)
bars <- ggplot(d,aes(day,value,fill=arm)) + geom_col(position="dodge") +
  scale_fill_manual(values=c('#11659A','#EF8D42')) + theme_bw()
plain <- bars + labs(title='Dose $x^{2}$', subtitle='样本 "A_2" 100%', caption='Batch \\ sample',
  x='Lane_A', y='$\\alpha$', fill='Cost $5') +
  scale_x_discrete(labels=c('A$5','B_10%','同组'))
chem <- bars + labs(title=expression(x[i]^2), subtitle='样本 "B_1" 90%', caption='Lot \\ tube',
  x=expression("H"[2]*"O"), y=expression(y^g), fill='Cost $5') +
  scale_x_discrete(labels=c('A$5','B_10%','同组'))
greek <- ggplot(d,aes(day,value,fill=arm)) + geom_col(position='dodge') +
  labs(title=expression(alpha^2),x=expression(CO[2]), y='Gain',fill='ID') +
  scale_fill_discrete(labels=expression(alpha,beta)) + theme(text=element_text(family='DejaVu Sans'))
fraction <- bars + labs(title=expression(frac(x, 2)),x="Week",y="Reads")
ggsave('plain.svg', plain, width=6.5, height=4)
ggsave('chem.svg', chem, width=5.5, height=4.25)
ggsave('greek.svg', greek, width=6, height=4)
ggsave('fraction.svg', fraction, width=5, height=3)
